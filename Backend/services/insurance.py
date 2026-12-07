"""Insurance records: one creation path for the admin screen and the patient portal."""
from datetime import date

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from models.insurance_model import InsuranceRecord
from models.patient import Patient
from schemas.insurance import InsuranceCreate
from services.booking import clinic_today, new_public_id


class InsuranceError(Exception):
    """An insurance request that cannot be honoured; the message is safe to show."""


def is_valid_on(record: InsuranceRecord, on: date | None = None) -> bool:
    on = on or clinic_today()
    return bool(record.is_active) and record.coverage_start <= on <= record.coverage_end


async def add_insurance(db: AsyncSession, patient_id: int, data: InsuranceCreate) -> InsuranceRecord:
    if await db.get(Patient, patient_id) is None:
        raise InsuranceError("Patient not found")

    taken = await db.execute(
        select(InsuranceRecord.id).where(InsuranceRecord.policy_number == data.policy_number)
    )
    if taken.first():
        raise InsuranceError("Policy number already exists")

    record = InsuranceRecord(
        **data.model_dump(exclude={"patient_id"}),
        patient_id=patient_id,
        insurance_id=await new_public_id(db, InsuranceRecord.insurance_id, "INS", 6),
    )
    db.add(record)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise InsuranceError("Policy number already exists")
    await db.refresh(record)
    return record
