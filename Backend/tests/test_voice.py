"""The AI agent and its endpoints, with Groq replaced by a scripted stand-in."""
from sqlalchemy import select

from conftest import llm_text, llm_tool, next_weekday
from database.db import AsyncSessionLocal
from models.appointment import Appointment
from routers import voice as voice_router
from services.booking import clinic_today
from services.voice_agent import MAX_HISTORY, AgentSession, VoiceAgent, trim_history


async def start(client, headers):
    response = await client.post("/api/voice/session/start", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["session_id"]


async def test_agent_books_through_tools_and_reports_them(client, rahul, groq):
    thursday = next_weekday("Thursday", weeks_ahead=1)   # Dr. Amit Verma (id 4) works Thursdays
    session_id = await start(client, rahul)

    groq.script = [
        llm_tool("check_insurance", {}),
        llm_tool("get_doctors", {"specialization": "Ortho"}),
        llm_tool("get_available_slots", {"doctor_id": 4, "date": str(thursday)}),
        # The model tries to book for a different patient and in 12-hour time.
        llm_tool("book_appointment", {"patient_id": 3, "doctor_id": "4", "appointment_date": str(thursday),
                                      "appointment_time": "2:00 PM", "reason": "Knee pain"}),
        llm_text("Your appointment is booked.\nFee: ₹1000 with Dr. Amit Verma."),
    ]
    response = await client.post("/api/voice/chat", headers=rahul,
                                 json={"session_id": session_id, "message": "Book an orthopedic next Thursday 2pm"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["response"] == "Your appointment is booked.\nFee: ₹1000 with Dr. Amit Verma."

    tools = body["tools"]
    assert [t["name"] for t in tools] == ["check_insurance", "get_doctors", "get_available_slots", "book_appointment"]
    assert all(t["ok"] for t in tools)
    assert tools[0]["summary"] == "✓ Policy verified — Active"
    assert tools[1]["summary"] == "✓ Found: Dr. Amit Verma"
    assert tools[3]["summary"].startswith("✓ Booked — APT-")

    async with AsyncSessionLocal() as db:
        result = await db.execute(select(Appointment).where(
            Appointment.doctor_id == 4, Appointment.appointment_date == thursday))
        appointment = result.scalar_one()
    assert appointment.patient_id == 1            # the logged-in patient, not the id the model sent
    assert appointment.appointment_time == "14:00"
    assert appointment.status.value == "confirmed"

    # The same slot again is refused and reported as a failure.
    groq.script = [
        llm_tool("book_appointment", {"doctor_id": 4, "appointment_date": str(thursday), "appointment_time": "14:00"}),
        llm_text("Sorry, that slot is taken."),
    ]
    retry = await client.post("/api/voice/chat", headers=rahul, json={"session_id": session_id, "message": "again"})
    assert retry.json()["tools"] == [{"name": "book_appointment", "ok": False, "summary": "✗ Slot already booked"}]


async def test_agent_refuses_bookings_outside_the_schedule(client, rahul, groq):
    session_id = await start(client, rahul)
    sunday = next_weekday("Sunday")
    groq.script = [
        llm_tool("book_appointment", {"doctor_id": 2, "appointment_date": "2020-01-06", "appointment_time": "10:00"}),
        llm_tool("book_appointment", {"doctor_id": 2, "appointment_date": str(sunday), "appointment_time": "03:00"}),
        llm_tool("get_available_slots", {"doctor_id": 2, "date": "next week"}),
        llm_text("I could not book that."),
    ]
    body = (await client.post("/api/voice/chat", headers=rahul,
                              json={"session_id": session_id, "message": "book it"})).json()
    assert [t["ok"] for t in body["tools"]] == [False, False, False]
    assert "past date" in body["tools"][0]["summary"]
    assert "not available on Sunday" in body["tools"][1]["summary"]


async def test_model_is_told_the_date_and_who_it_is_talking_to(client, rahul, admin, groq):
    await start(client, rahul)
    system = groq.requests[-1]["messages"][0]
    assert system["role"] == "system"
    assert clinic_today().isoformat() in system["content"]
    assert "Rahul Singh" in system["content"]
    assert groq.requests[-1]["model"] == "openai/gpt-oss-120b"

    await start(client, admin)
    assert "clinic staff" in groq.requests[-1]["messages"][0]["content"]


async def test_patient_session_cannot_reach_other_patients(client, rahul, groq):
    session_id = await start(client, rahul)
    groq.script = [
        llm_tool("lookup_patient", {"query": "Anita"}),
        llm_tool("check_insurance", {"patient_id": 2}),
        llm_tool("get_appointments", {"patient_id": 2}),
        llm_text("Here is your record."),
    ]
    await client.post("/api/voice/chat", headers=rahul, json={"session_id": session_id, "message": "show Anita"})
    tool_results = [m["content"] for m in groq.requests[-1]["messages"] if m["role"] == "tool"]
    assert len(tool_results) == 3
    assert "Rahul Singh" in tool_results[0] and "Anita" not in tool_results[0]
    assert "HDFC-POL-123456" in tool_results[1]          # Rahul's own policy, not patient 2's
    assert "Anita" not in "".join(tool_results)


async def test_admin_session_must_name_the_patient(client, admin, groq):
    session_id = await start(client, admin)
    groq.script = [
        llm_tool("check_insurance", {}),
        llm_tool("lookup_patient", {"query": "Vikram"}),
        llm_tool("get_appointments", {"patient_id": 3}),
        llm_text("Done."),
    ]
    body = (await client.post("/api/voice/chat", headers=admin,
                              json={"session_id": session_id, "message": "check Vikram"})).json()
    assert [t["ok"] for t in body["tools"]] == [False, True, True]
    assert body["tools"][1]["summary"] == "✓ Patient found: Vikram Rao"


async def test_voice_chat_returns_json_with_any_characters(client, rahul, groq):
    session_id = await start(client, rahul)
    groq.transcript = "  book cardiologist  "
    groq.script = [llm_text("Sure.\nDr. Rajan Mehta charges ₹1200. नमस्ते!")]
    response = await client.post(f"/api/voice/voice-chat?session_id={session_id}", headers=rahul,
                                 files={"audio": ("recording.webm", b"fake-audio", "audio/webm")})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["transcript"] == "book cardiologist"
    assert body["response"].startswith("Sure.\nDr. Rajan Mehta charges ₹1200.")
    assert body["tools"] == []

    groq.transcript = ""
    silent = await client.post(f"/api/voice/voice-chat?session_id={session_id}", headers=rahul,
                               files={"audio": ("recording.webm", b"fake-audio", "audio/webm")})
    assert silent.status_code == 200 and "couldn't hear" in silent.json()["response"]

    too_big = await client.post(f"/api/voice/voice-chat?session_id={session_id}", headers=rahul,
                                files={"audio": ("recording.webm", b"x" * (voice_router.MAX_AUDIO_BYTES + 1), "audio/webm")})
    assert too_big.status_code == 413


async def test_groq_failure_gives_a_polite_reply_not_a_crash(client, rahul, groq):
    session_id = await start(client, rahul)
    groq.script = [RuntimeError("tool_use_failed"), llm_text("Recovered on the retry.")]
    ok = await client.post("/api/voice/chat", headers=rahul, json={"session_id": session_id, "message": "hi"})
    assert ok.json()["response"] == "Recovered on the retry."

    groq.script = [RuntimeError("down"), RuntimeError("still down")]
    failed = await client.post("/api/voice/chat", headers=rahul, json={"session_id": session_id, "message": "hi"})
    assert failed.status_code == 200
    assert failed.json()["response"] == "I'm having trouble right now. Please try again."


async def test_missing_groq_key_is_reported_clearly(client, rahul, monkeypatch):
    from config import settings
    monkeypatch.setattr(settings, "GROQ_API_KEY", "")
    response = await client.post("/api/voice/session/start", headers=rahul)
    assert response.status_code == 503 and "not configured" in response.json()["detail"]


async def test_sessions_belong_to_their_owner(client, rahul, anita, groq):
    session_id = await start(client, rahul)
    assert voice_router.sessions[session_id].patient_id == 1

    # Someone else using the same id gets a fresh conversation about themselves.
    await client.post("/api/voice/chat", headers=anita, json={"session_id": session_id, "message": "hello"})
    assert voice_router.sessions[session_id].patient_id == 2
    assert "Anita Patel" in groq.requests[-1]["messages"][0]["content"]

    # Ending it as the wrong user leaves it alone; the owner can end it.
    await client.delete(f"/api/voice/session/{session_id}", headers=rahul)
    assert session_id in voice_router.sessions
    await client.delete(f"/api/voice/session/{session_id}", headers=anita)
    assert session_id not in voice_router.sessions


def test_history_is_trimmed_at_a_user_message():
    history = []
    for turn in range(MAX_HISTORY):
        history += [
            {"role": "user", "content": f"q{turn}"},
            {"role": "assistant", "content": None, "tool_calls": [{"id": f"c{turn}"}]},
            {"role": "tool", "tool_call_id": f"c{turn}", "content": "{}"},
            {"role": "assistant", "content": f"a{turn}"},
        ]
        history = trim_history(history)
        assert len(history) <= MAX_HISTORY
        assert history[0]["role"] == "user"
    assert history[-1]["content"] == f"a{MAX_HISTORY - 1}"


async def test_unknown_tool_and_bad_arguments_do_not_crash():
    async with AsyncSessionLocal() as db:
        agent = VoiceAgent(db, AgentSession(owner="patient:1", patient_id=1))
        result, event = await agent.run_tool("delete_everything", {})
        assert event == {"name": "delete_everything", "ok": False, "summary": "✗ Unknown tool"}
        result, event = await agent.run_tool("get_available_slots", {"date": "2030-01-01"})   # no doctor_id
        assert event["ok"] is False and "error" in result
