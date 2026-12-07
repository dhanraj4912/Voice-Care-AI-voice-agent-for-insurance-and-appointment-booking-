"""The booking assistant: one LLM that works through the clinic's tools.

Each turn the model may call tools (look up a patient, list doctors, check
slots, book, check insurance). Every tool call is recorded and returned to the
frontend, which is what drives the agents panel on screen.
"""
import io
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import date, timedelta

from groq import AsyncGroq
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from models.appointment import Appointment, AppointmentStatus
from models.doctor import Doctor
from models.insurance_model import InsuranceRecord
from models.patient import Patient
from services.booking import BookingError, clinic_now, create_appointment, free_slots
from services.insurance import is_valid_on

logger = logging.getLogger("voicecare.agent")

MAX_TOOL_ROUNDS = 6    # LLM calls allowed per user message
MAX_HISTORY = 24       # messages kept per conversation
FAILURE_REPLY = "I'm having trouble right now. Please try again."


class AgentUnavailable(Exception):
    """The AI service is not configured."""


_client: AsyncGroq | None = None


def get_client() -> AsyncGroq:
    global _client
    if not settings.GROQ_API_KEY:
        raise AgentUnavailable("GROQ_API_KEY is not set")
    if _client is None:
        _client = AsyncGroq(api_key=settings.GROQ_API_KEY, timeout=30.0)
    return _client


SYSTEM_PROMPT = """You are VoiceCare AI, a friendly assistant for a medical clinic.
You help with booking doctor appointments, checking free time slots, verifying health \
insurance, and looking up a patient's record and appointments.

Rules:
- Use the tools for every fact about patients, doctors, slots, insurance and appointments. \
Never invent names, IDs, slots or appointment IDs.
- Before calling book_appointment, confirm the doctor, date, time and reason with the user.
- Only say an appointment is booked after book_appointment returns success, and give its appointment ID.
- If a tool reports an error or a slot that is not free, say so plainly and offer the nearest alternatives.
- Tools take dates as YYYY-MM-DD and times as 24-hour HH:MM.
- Replies are read aloud, so keep them short and in plain sentences. No markdown, lists or tables.
- Politely decline anything unrelated to the clinic, and do not give medical advice or diagnoses."""

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "lookup_patient",
            "description": "Look up a patient by name, phone number or patient ID",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Patient name, phone or ID"}
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_doctors",
            "description": "List the clinic's doctors, optionally filtered by specialization",
            "parameters": {
                "type": "object",
                "properties": {
                    "specialization": {
                        "type": "string",
                        "description": "For example Cardiologist or General Physician",
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_available_slots",
            "description": "Free appointment slots for a doctor on a date",
            "parameters": {
                "type": "object",
                "properties": {
                    "doctor_id": {"type": "integer", "description": "The doctor's numeric id from get_doctors"},
                    "date": {"type": "string", "description": "YYYY-MM-DD"},
                },
                "required": ["doctor_id", "date"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "book_appointment",
            "description": "Book an appointment. Call only after the user has confirmed the details.",
            "parameters": {
                "type": "object",
                "properties": {
                    "patient_id": {
                        "type": "integer",
                        "description": "The patient's numeric id. Leave out for the logged-in patient.",
                    },
                    "doctor_id": {"type": "integer"},
                    "appointment_date": {"type": "string", "description": "YYYY-MM-DD"},
                    "appointment_time": {"type": "string", "description": "HH:MM (24-hour)"},
                    "reason": {"type": "string"},
                    "insurance_used": {"type": "string", "description": "Policy number, if the patient wants to use one"},
                },
                "required": ["doctor_id", "appointment_date", "appointment_time"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_insurance",
            "description": "Check a patient's insurance policies and whether they are valid today",
            "parameters": {
                "type": "object",
                "properties": {
                    "patient_id": {
                        "type": "integer",
                        "description": "The patient's numeric id. Leave out for the logged-in patient.",
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_appointments",
            "description": "List a patient's appointments, newest first",
            "parameters": {
                "type": "object",
                "properties": {
                    "patient_id": {
                        "type": "integer",
                        "description": "The patient's numeric id. Leave out for the logged-in patient.",
                    }
                },
            },
        },
    },
]


@dataclass
class AgentSession:
    """One conversation. Holds only plain data, never a database connection."""
    owner: str                      # "admin:0" or "patient:<id>"
    patient_id: int | None = None   # set when the conversation belongs to one patient
    history: list[dict] = field(default_factory=list)
    last_used: float = field(default_factory=time.monotonic)


def trim_history(history: list[dict]) -> list[dict]:
    """Keep the recent messages, always starting at a user message.

    Cutting anywhere else could leave a tool result without the assistant
    message that asked for it, which the API rejects.
    """
    if len(history) <= MAX_HISTORY:
        return history
    tail = history[-MAX_HISTORY:]
    for index, message in enumerate(tail):
        if message["role"] == "user":
            return tail[index:]
    return tail[-1:]


def _parse_date(value) -> date:
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise BookingError(f"'{value}' is not a valid date. Use YYYY-MM-DD.")


class VoiceAgent:
    def __init__(self, db: AsyncSession, session: AgentSession):
        self.db = db
        self.session = session

    # ── Prompt ───────────────────────────────────────────────────────────────
    async def _system_prompt(self) -> str:
        now = clinic_now()
        tomorrow = now.date() + timedelta(days=1)
        parts = [
            SYSTEM_PROMPT,
            f"Today is {now:%A}, {now.day} {now:%B %Y} ({now.date().isoformat()}) and the time at the "
            f"clinic is {now:%H:%M}. Tomorrow is {tomorrow:%A}, {tomorrow.isoformat()}.",
        ]
        if self.session.patient_id:
            patient = await self.db.get(Patient, self.session.patient_id)
            name = patient.full_name if patient else "the patient"
            parts.append(
                f"You are talking to the logged-in patient {name}. Every booking, insurance check and "
                "appointment lookup is for this patient, so never ask for a patient id and never look "
                "up or discuss another patient."
            )
        else:
            parts.append(
                "You are talking to clinic staff. Use lookup_patient to find the patient they are "
                "helping and pass that patient's numeric id to the other tools."
            )
        return "\n\n".join(parts)

    # ── Tools ────────────────────────────────────────────────────────────────
    def _patient_for(self, args: dict) -> int:
        """The patient a tool call applies to. A patient's session is locked to that patient."""
        if self.session.patient_id:
            return self.session.patient_id
        if args.get("patient_id") in (None, ""):
            raise BookingError("patient_id is required. Use lookup_patient first.")
        return int(args["patient_id"])

    async def _lookup_patient(self, args: dict):
        if self.session.patient_id:
            result = await self.db.execute(select(Patient).where(Patient.id == self.session.patient_id))
        else:
            pattern = f"%{str(args.get('query', '')).strip()}%"
            result = await self.db.execute(
                select(Patient)
                .where(or_(
                    Patient.full_name.ilike(pattern),
                    Patient.phone.ilike(pattern),
                    Patient.patient_id.ilike(pattern),
                ))
                .limit(5)
            )
        patients = result.scalars().all()
        if not patients:
            return {"found": False, "message": "No patient found"}, "✗ No patient found", False
        data = [{
            "id": p.id,
            "patient_id": p.patient_id,
            "name": p.full_name,
            "phone": p.phone,
            "dob": str(p.date_of_birth),
            "blood_group": p.blood_group,
        } for p in patients]
        summary = f"✓ Patient found: {patients[0].full_name}" if len(patients) == 1 else f"✓ {len(patients)} patients found"
        return data, summary, True

    async def _get_doctors(self, args: dict):
        query = select(Doctor).order_by(Doctor.id)
        specialization = str(args.get("specialization") or "").strip()
        if specialization:
            query = query.where(Doctor.specialization.ilike(f"%{specialization}%"))
        doctors = (await self.db.execute(query)).scalars().all()
        if not doctors:
            return {"found": False, "message": "No doctors match"}, "✗ No doctors found", False
        data = [{
            "id": d.id,
            "doctor_id": d.doctor_id,
            "name": d.full_name,
            "specialization": d.specialization,
            "available_days": d.available_days,
            "fee": d.consultation_fee,
            "rating": d.rating,
        } for d in doctors]
        summary = f"✓ Found: {doctors[0].full_name}" if len(doctors) == 1 else f"✓ {len(doctors)} doctors found"
        return data, summary, True

    async def _get_available_slots(self, args: dict):
        on = _parse_date(args.get("date"))
        doctor = await self.db.get(Doctor, int(args["doctor_id"]))
        if not doctor:
            return {"error": "Doctor not found"}, "✗ Doctor not found", False
        slots, reason = await free_slots(self.db, doctor, on)
        data = {"doctor": doctor.full_name, "date": on.isoformat(), "day": on.strftime("%A"), "slots": slots}
        if reason:
            data["message"] = reason
            return data, f"✗ {reason}", False
        if not slots:
            data["message"] = "Fully booked on this date"
            return data, "✗ No free slots", False
        return data, f"✓ {len(slots)} slots free", True

    async def _book_appointment(self, args: dict):
        try:
            appointment = await create_appointment(
                self.db,
                patient_id=self._patient_for(args),
                doctor_id=int(args["doctor_id"]),
                appointment_date=_parse_date(args.get("appointment_date")),
                appointment_time=str(args.get("appointment_time", "")),
                reason=args.get("reason") or "General consultation",
                insurance_used=args.get("insurance_used") or None,
                status=AppointmentStatus.confirmed,
            )
        except BookingError as error:
            return {"success": False, "message": str(error)}, f"✗ {error}", False
        doctor = await self.db.get(Doctor, appointment.doctor_id)
        data = {
            "success": True,
            "appointment_id": appointment.appointment_id,
            "patient_id": appointment.patient_id,
            "doctor": doctor.full_name if doctor else "Unknown",
            "date": appointment.appointment_date.isoformat(),
            "time": appointment.appointment_time,
            "status": appointment.status.value,
        }
        return data, f"✓ Booked — {appointment.appointment_id}", True

    async def _check_insurance(self, args: dict):
        result = await self.db.execute(
            select(InsuranceRecord).where(
                InsuranceRecord.patient_id == self._patient_for(args),
                InsuranceRecord.is_active.is_(True),
            )
        )
        records = result.scalars().all()
        if not records:
            return {"found": False, "message": "No insurance on file"}, "✗ No active policy found", False
        data = [{
            "insurance_id": r.insurance_id,
            "provider": r.provider_name,
            "policy_number": r.policy_number,
            "plan": r.plan_name,
            "sum_insured": r.sum_insured,
            "valid": is_valid_on(r),
            "expiry": str(r.coverage_end),
            "covers_outpatient": r.covers_outpatient,
            "covers_hospitalization": r.covers_hospitalization,
        } for r in records]
        if any(item["valid"] for item in data):
            return data, "✓ Policy verified — Active", True
        return data, "✗ Policy expired", False

    async def _get_appointments(self, args: dict):
        result = await self.db.execute(
            select(Appointment, Doctor.full_name)
            .join(Doctor, Doctor.id == Appointment.doctor_id)
            .where(Appointment.patient_id == self._patient_for(args))
            .order_by(Appointment.appointment_date.desc(), Appointment.appointment_time.desc())
            .limit(10)
        )
        rows = result.all()
        data = [{
            "appointment_id": a.appointment_id,
            "doctor": doctor_name,
            "date": a.appointment_date.isoformat(),
            "time": a.appointment_time,
            "status": a.status.value,
            "reason": a.reason,
        } for a, doctor_name in rows]
        if not data:
            return {"found": False, "message": "No appointments yet"}, "✓ No appointments yet", True
        return data, f"✓ {len(data)} appointment{'s' if len(data) != 1 else ''} found", True

    async def run_tool(self, name: str, args: dict) -> tuple[str, dict]:
        """Run one tool. Returns the JSON for the model and an event for the frontend."""
        handlers = {
            "lookup_patient": self._lookup_patient,
            "get_doctors": self._get_doctors,
            "get_available_slots": self._get_available_slots,
            "book_appointment": self._book_appointment,
            "check_insurance": self._check_insurance,
            "get_appointments": self._get_appointments,
        }
        handler = handlers.get(name)
        if handler is None:
            data, summary, ok = {"error": f"There is no tool called {name}"}, "✗ Unknown tool", False
        else:
            try:
                data, summary, ok = await handler(args)
            except BookingError as error:
                data, summary, ok = {"error": str(error)}, f"✗ {error}", False
            except (KeyError, TypeError, ValueError) as error:
                data, summary, ok = {"error": f"Bad or missing argument: {error}"}, "✗ Could not run", False
            except Exception:
                logger.exception("Tool %s failed", name)
                await self.db.rollback()
                data, summary, ok = {"error": "The tool failed. Try again."}, "✗ Could not run", False
        return json.dumps(data, ensure_ascii=False), {"name": name, "ok": ok, "summary": summary}

    # ── Conversation ─────────────────────────────────────────────────────────
    async def _complete(self, messages: list[dict]):
        client = get_client()
        request = dict(
            model=settings.GROQ_CHAT_MODEL,
            messages=messages,
            tools=TOOLS,
            tool_choice="auto",
            temperature=0.1,
            max_tokens=2048,
        )
        try:
            return await client.chat.completions.create(**request)
        except Exception as error:
            # Groq sometimes rejects a malformed tool call from the model; one retry usually clears it.
            logger.warning("Groq request failed (%s: %s); retrying once", type(error).__name__, error)
            return await client.chat.completions.create(**request)

    async def chat(self, user_message: str) -> dict:
        session = self.session
        session.last_used = time.monotonic()
        session.history.append({"role": "user", "content": user_message})
        session.history = trim_history(session.history)

        system = {"role": "system", "content": await self._system_prompt()}
        events: list[dict] = []

        for _ in range(MAX_TOOL_ROUNDS):
            try:
                response = await self._complete([system] + session.history)
            except AgentUnavailable:
                raise
            except Exception as error:
                logger.error("Groq request failed twice (%s: %s)", type(error).__name__, error)
                session.history.append({"role": "assistant", "content": FAILURE_REPLY})
                return {"response": FAILURE_REPLY, "tools": events}

            message = response.choices[0].message
            if not message.tool_calls:
                reply = (message.content or "").strip() or "How can I help you today?"
                session.history.append({"role": "assistant", "content": reply})
                return {"response": reply, "tools": events}

            session.history.append({
                "role": "assistant",
                "content": message.content,
                "tool_calls": [{
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.function.name, "arguments": call.function.arguments},
                } for call in message.tool_calls],
            })
            for call in message.tool_calls:
                try:
                    args = json.loads(call.function.arguments or "{}")
                    if not isinstance(args, dict):
                        raise ValueError("arguments must be a JSON object")
                    result, event = await self.run_tool(call.function.name, args)
                except ValueError as error:
                    result = json.dumps({"error": f"Could not read the tool arguments: {error}"})
                    event = {"name": call.function.name, "ok": False, "summary": "✗ Could not run"}
                logger.info("tool %s -> %s", call.function.name, event["summary"])
                events.append(event)
                session.history.append({"role": "tool", "tool_call_id": call.id, "content": result})

        reply = "I've processed your request. Please check your appointments tab."
        session.history.append({"role": "assistant", "content": reply})
        return {"response": reply, "tools": events}


async def transcribe_audio(audio_bytes: bytes, filename: str = "recording.webm") -> str:
    """Speech to text with Whisper on Groq."""
    audio_file = io.BytesIO(audio_bytes)
    audio_file.name = filename
    transcript = await get_client().audio.transcriptions.create(
        model=settings.GROQ_STT_MODEL,
        file=audio_file,
    )
    return (transcript.text or "").strip()
