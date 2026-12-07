from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.db import get_db
from models.insurance_model import InsuranceRecord
from schemas.insurance import InsuranceCreate, InsuranceOut, InsuranceVerify
from services.insurance import InsuranceError, add_insurance, is_valid_on
from services.security import CurrentUser, get_current_user, own_patient_id

router = APIRouter()


@router.get("/patient/{patient_id}", response_model=list[InsuranceOut])
async def get_patient_insurance(
    patient_id: int,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    patient_id = own_patient_id(user, patient_id)
    result = await db.execute(
        select(InsuranceRecord).where(InsuranceRecord.patient_id == patient_id).order_by(InsuranceRecord.id)
    )
    return result.scalars().all()


@router.post("/", response_model=InsuranceOut, status_code=201)
async def create_insurance(
    data: InsuranceCreate,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    patient_id = own_patient_id(user, data.patient_id)
    try:
        return await add_insurance(db, patient_id, data)
    except InsuranceError as error:
        raise HTTPException(status_code=400, detail=str(error))


@router.post("/verify")
async def verify_insurance(
    data: InsuranceVerify,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    patient_id = own_patient_id(user, data.patient_id)
    result = await db.execute(
        select(InsuranceRecord).where(
            InsuranceRecord.patient_id == patient_id,
            InsuranceRecord.policy_number == data.policy_number,
            InsuranceRecord.is_active.is_(True),
        )
    )
    record = result.scalar_one_or_none()
    if not record:
        return {"valid": False, "message": "Insurance not found or inactive"}
    if not is_valid_on(record):
        return {"valid": False, "message": "Policy expired"}
    return {
        "valid": True,
        "provider": record.provider_name,
        "plan": record.plan_name,
        "sum_insured": record.sum_insured,
        "covers_outpatient": record.covers_outpatient,
        "covers_hospitalization": record.covers_hospitalization,
        "expiry": str(record.coverage_end),
    }
