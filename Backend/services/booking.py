"""The one place where slots are computed and appointments are created.

The admin screen, the patient portal and the AI agent all book through
`create_appointment`, so they all follow the same rules.
"""
import random
import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from models.appointment import Appointment, AppointmentStatus
from models.doctor import Doctor
from models.patient import Patient


class BookingError(Exception):
    """A booking request that cannot be honoured; the message is safe to show."""


def clinic_now() -> datetime:
    return datetime.now(ZoneInfo(settings.CLINIC_TIMEZONE))


def clinic_today() -> date:
    return clinic_now().date()


_TIME = re.compile(r"^\s*(\d{1,2})(?::(\d{2}))?(?::\d{2})?\s*([ap]\.?m\.?)?\s*$", re.IGNORECASE)


def normalize_time(value: str) -> str:
    """Turn '9:30', '09:30:00', '3 pm' or '3:00 PM' into 'HH:MM'."""
    match = _TIME.match(str(value))
    if not match:
        raise BookingError(f"'{value}' is not a valid time. Use HH:MM, for example 10:30.")
    hour, minute, meridiem = int(match.group(1)), int(match.group(2) or 0), match.group(3)
    if meridiem:
        meridiem = meridiem.lower().replace(".", "")
        if not 1 <= hour <= 12:
            raise BookingError(f"'{value}' is not a valid time.")
        hour = hour % 12 + (12 if meridiem == "pm" else 0)
    if hour > 23 or minute > 59:
        raise BookingError(f"'{value}' is not a valid time.")
    return f"{hour:02d}:{minute:02d}"


async def new_public_id(db: AsyncSession, column, prefix: str, digits: int) -> str:
    """A random human-friendly id such as APT-482913 that is not already in use."""
    low, high = 10 ** (digits - 1), 10**digits - 1
    for _ in range(20):
        candidate = f"{prefix}-{random.randint(low, high)}"
        taken = await db.execute(select(column).where(column == candidate))
        if taken.first() is None:
            return candidate
    raise RuntimeError(f"Could not generate a unique {prefix} id")


async def free_slots(db: AsyncSession, doctor: Doctor, on: date) -> tuple[list[str], str | None]:
    """Free slots for a doctor on a date, plus a reason when there are none to offer."""
    today = clinic_today()
    if on < today:
        return [], "That date is in the past"

    day_name = on.strftime("%A")
    if day_name not in (doctor.available_days or []):
        return [], f"Doctor not available on {day_name}"

    booked = await db.execute(
        select(Appointment.appointment_time).where(
            Appointment.doctor_id == doctor.id,
            Appointment.appointment_date == on,
            Appointment.status != AppointmentStatus.cancelled,
        )
    )
    taken = {row[0] for row in booked.all()}
    slots = [slot for slot in (doctor.available_slots or []) if slot not in taken]

    if on == today:
        current = clinic_now().strftime("%H:%M")
        slots = [slot for slot in slots if slot > current]

    return slots, None


async def create_appointment(
    db: AsyncSession,
    *,
    patient_id: int,
    doctor_id: int,
    appointment_date: date,
    appointment_time: str,
    reason: str | None = None,
    insurance_used: str | None = None,
    status: AppointmentStatus = AppointmentStatus.pending,
) -> Appointment:
    if await db.get(Patient, patient_id) is None:
        raise BookingError("Patient not found")
    doctor = await db.get(Doctor, doctor_id)
    if doctor is None:
        raise BookingError("Doctor not found")

    slot = normalize_time(appointment_time)
    today = clinic_today()
    if appointment_date < today:
        raise BookingError("Appointments cannot be booked for a past date")

    day_name = appointment_date.strftime("%A")
    if day_name not in (doctor.available_days or []):
        raise BookingError(f"{doctor.full_name} is not available on {day_name}")
    if slot not in (doctor.available_slots or []):
        raise BookingError(f"{doctor.full_name} has no {slot} slot")
    if appointment_date == today and slot <= clinic_now().strftime("%H:%M"):
        raise BookingError("That time has already passed today")

    existing = await db.execute(
        select(Appointment.id).where(
            Appointment.doctor_id == doctor_id,
            Appointment.appointment_date == appointment_date,
            Appointment.appointment_time == slot,
            Appointment.status != AppointmentStatus.cancelled,
        )
    )
    if existing.first() is not None:
        raise BookingError("Slot already booked")

    appointment = Appointment(
        appointment_id=await new_public_id(db, Appointment.appointment_id, "APT", 6),
        patient_id=patient_id,
        doctor_id=doctor_id,
        appointment_date=appointment_date,
        appointment_time=slot,
        reason=reason,
        insurance_used=insurance_used,
        status=status,
    )
    db.add(appointment)
    try:
        await db.commit()
    except IntegrityError:
        # Another request took the slot between the check above and the insert.
        await db.rollback()
        raise BookingError("Slot already booked")
    await db.refresh(appointment)
    return appointment
