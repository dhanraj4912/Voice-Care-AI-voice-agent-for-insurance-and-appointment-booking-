from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from database.db import get_db
from models.patient import Patient
from schemas.patient import PatientCreate, PatientOut
from services.booking import new_public_id
from services.security import require_admin

# Patient records are for the admin only; patients use /api/portal.
router = APIRouter(dependencies=[Depends(require_admin)])


@router.get("/", response_model=list[PatientOut])
async def list_patients(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Patient).order_by(Patient.created_at.desc(), Patient.id))
    return result.scalars().all()


@router.get("/search", response_model=list[PatientOut])
async def search_patients(q: str, db: AsyncSession = Depends(get_db)):
    pattern = f"%{q.strip()}%"
    result = await db.execute(
        select(Patient)
        .where(
            or_(
                Patient.full_name.ilike(pattern),
                Patient.phone.ilike(pattern),
                Patient.patient_id.ilike(pattern),
                Patient.email.ilike(pattern),
            )
        )
        .order_by(Patient.created_at.desc(), Patient.id)
    )
    return result.scalars().all()


@router.get("/{patient_id}", response_model=PatientOut)
async def get_patient(patient_id: int, db: AsyncSession = Depends(get_db)):
    patient = await db.get(Patient, patient_id)
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    return patient


@router.post("/", response_model=PatientOut, status_code=201)
async def create_patient(data: PatientCreate, db: AsyncSession = Depends(get_db)):
    taken = await db.execute(select(Patient.id).where(Patient.phone == data.phone))
    if taken.first():
        raise HTTPException(status_code=400, detail="Phone number already registered")
    if data.email:
        taken = await db.execute(select(Patient.id).where(Patient.email == data.email))
        if taken.first():
            raise HTTPException(status_code=400, detail="Email already registered")

    patient = Patient(
        **data.model_dump(),
        patient_id=await new_public_id(db, Patient.patient_id, "PAT", 5),
    )
    db.add(patient)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=400, detail="Phone number or email already registered")
    await db.refresh(patient)
    return patient


@router.delete("/{patient_id}")
async def delete_patient(patient_id: int, db: AsyncSession = Depends(get_db)):
    patient = await db.get(Patient, patient_id)
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    # Their appointments and insurance records go with them (ON DELETE CASCADE).
    await db.delete(patient)
    await db.commit()
    return {"message": "Patient deleted"}
