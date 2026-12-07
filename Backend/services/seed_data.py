"""Load the demo doctors, patients and one insurance policy.

Run from the Backend folder:  python -m services.seed_data
Safe to run more than once: rows that already exist are left alone.
"""
import asyncio
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import select  # noqa: E402

from config import settings  # noqa: E402
from database.db import AsyncSessionLocal, engine, init_db  # noqa: E402
from models.doctor import Doctor  # noqa: E402
from models.insurance_model import InsuranceRecord  # noqa: E402
from models.patient import Patient  # noqa: E402
from services.security import hash_password  # noqa: E402

DOCTORS = [
    dict(doctor_id="DOC-001", full_name="Dr. Priya Sharma", specialization="General Physician",
         qualification="MBBS, MD", phone="9811000001", email="priya@voicecare.com",
         available_days=["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"],
         available_slots=["09:00", "09:30", "10:00", "10:30", "11:00", "14:00", "14:30", "15:00"],
         consultation_fee=500.0, rating=4.8),
    dict(doctor_id="DOC-002", full_name="Dr. Rajan Mehta", specialization="Cardiologist",
         qualification="MBBS, DM Cardiology", phone="9811000002", email="rajan@voicecare.com",
         available_days=["Monday", "Wednesday", "Friday"],
         available_slots=["10:00", "10:30", "11:00", "15:00", "15:30", "16:00"],
         consultation_fee=1200.0, rating=4.9),
    dict(doctor_id="DOC-003", full_name="Dr. Sneha Gupta", specialization="Dermatologist",
         qualification="MBBS, MD Dermatology", phone="9811000003", email="sneha@voicecare.com",
         available_days=["Tuesday", "Thursday", "Saturday"],
         available_slots=["09:00", "09:30", "10:00", "10:30", "11:00"],
         consultation_fee=800.0, rating=4.7),
    dict(doctor_id="DOC-004", full_name="Dr. Amit Verma", specialization="Orthopedic",
         qualification="MBBS, MS Ortho", phone="9811000004", email="amit@voicecare.com",
         available_days=["Monday", "Tuesday", "Thursday", "Friday"],
         available_slots=["09:00", "10:00", "11:00", "14:00", "15:00", "16:00"],
         consultation_fee=1000.0, rating=4.6),
]

# (record, demo password)
PATIENTS = [
    (dict(patient_id="PAT-10001", full_name="Rahul Singh", date_of_birth=date(1990, 5, 15),
          phone="9900001111", email="rahul@email.com", blood_group="B+", address="Mathura, UP"), "rahul123"),
    (dict(patient_id="PAT-10002", full_name="Anita Patel", date_of_birth=date(1985, 8, 22),
          phone="9900002222", email="anita@email.com", blood_group="O+", address="Agra, UP"), "anita123"),
    (dict(patient_id="PAT-10003", full_name="Vikram Rao", date_of_birth=date(1978, 3, 10),
          phone="9900003333", email="vikram@email.com", blood_group="A+", address="Delhi"), "vikram123"),
]


async def seed() -> None:
    await init_db()
    async with AsyncSessionLocal() as db:
        for data in DOCTORS:
            exists = await db.execute(select(Doctor.id).where(Doctor.doctor_id == data["doctor_id"]))
            if exists.first() is None:
                db.add(Doctor(**data))

        for data, password in PATIENTS:
            exists = await db.execute(select(Patient.id).where(Patient.patient_id == data["patient_id"]))
            if exists.first() is None:
                db.add(Patient(**data, password_hash=hash_password(password), is_approved=True))
        await db.commit()

        rahul = (await db.execute(select(Patient).where(Patient.patient_id == "PAT-10001"))).scalar_one()
        exists = await db.execute(select(InsuranceRecord.id).where(InsuranceRecord.insurance_id == "INS-001"))
        if exists.first() is None:
            this_year = date.today().year
            db.add(InsuranceRecord(
                insurance_id="INS-001", patient_id=rahul.id, provider_name="HDFC ERGO",
                policy_number="HDFC-POL-123456", plan_name="Optima Restore",
                sum_insured=500000.0, premium_amount=8500.0,
                # Dates move with the calendar so the demo policy does not sit there expired.
                coverage_start=date(this_year, 1, 1), coverage_end=date(this_year + 1, 12, 31),
                covers_hospitalization=True, covers_outpatient=True,
            ))
            await db.commit()

    await engine.dispose()
    print("Database seeded.")
    print(f"  Admin:  {settings.ADMIN_EMAIL} (password comes from ADMIN_PASSWORD in .env)")
    for data, password in PATIENTS:
        print(f"  {data['full_name'].split()[0]}: {data['email']} / {password}")


if __name__ == "__main__":
    asyncio.run(seed())
