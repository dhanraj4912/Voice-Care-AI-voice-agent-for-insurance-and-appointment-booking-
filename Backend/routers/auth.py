import asyncio
import hmac

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from database.db import get_db
from models.patient import Patient
from schemas.auth import LoginRequest, RegisterRequest
from schemas.patient import AccountOut
from services.booking import new_public_id
from services.security import (
    create_access_token,
    hash_password,
    needs_rehash,
    require_admin,
    verify_password,
)

router = APIRouter()

INVALID_LOGIN = HTTPException(status_code=401, detail="Invalid email or password")


@router.post("/register", status_code=201)
async def register(data: RegisterRequest, db: AsyncSession = Depends(get_db)):
    if data.email == settings.ADMIN_EMAIL:
        raise HTTPException(status_code=400, detail="Email already registered")

    taken = await db.execute(select(Patient.id).where(Patient.email == data.email))
    if taken.first():
        raise HTTPException(status_code=400, detail="Email already registered")
    taken = await db.execute(select(Patient.id).where(Patient.phone == data.phone))
    if taken.first():
        raise HTTPException(status_code=400, detail="Phone number already registered")

    patient = Patient(
        patient_id=await new_public_id(db, Patient.patient_id, "PAT", 5),
        full_name=data.full_name,
        email=data.email,
        phone=data.phone,
        # Hashing is slow on purpose, so keep it off the event loop.
        password_hash=await asyncio.to_thread(hash_password, data.password),
        date_of_birth=data.date_of_birth,
        blood_group=data.blood_group,
        address=data.address,
        is_approved=not settings.REQUIRE_ADMIN_APPROVAL,
    )
    db.add(patient)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=400, detail="Email or phone number already registered")

    message = (
        "Registration received. You can log in once an admin approves your account."
        if settings.REQUIRE_ADMIN_APPROVAL
        else "Registration successful! You can now login."
    )
    return {"message": message, "patient_id": patient.patient_id}


@router.post("/login")
async def login(data: LoginRequest, db: AsyncSession = Depends(get_db)):
    email = data.email.strip().lower()

    if email == settings.ADMIN_EMAIL:
        if not hmac.compare_digest(data.password.encode(), settings.ADMIN_PASSWORD.encode()):
            raise INVALID_LOGIN
        return {
            "token": create_access_token(0, "admin"),
            "user": {
                "id": 0,
                "patient_id": "ADMIN",
                "full_name": "Administrator",
                "email": settings.ADMIN_EMAIL,
                "role": "admin",
                "is_approved": True,
            },
        }

    result = await db.execute(select(Patient).where(Patient.email == email))
    patient = result.scalar_one_or_none()
    if patient is None or not patient.password_hash:
        raise INVALID_LOGIN
    if not await asyncio.to_thread(verify_password, data.password, patient.password_hash):
        raise INVALID_LOGIN
    if not patient.is_approved:
        raise HTTPException(status_code=403, detail="Account pending admin approval")

    if needs_rehash(patient.password_hash):
        patient.password_hash = await asyncio.to_thread(hash_password, data.password)
        await db.commit()

    return {
        "token": create_access_token(patient.id, "patient"),
        "user": {
            "id": patient.id,
            "patient_id": patient.patient_id,
            "full_name": patient.full_name,
            "email": patient.email,
            "phone": patient.phone,
            "blood_group": patient.blood_group,
            "role": "patient",
            "is_approved": patient.is_approved,
        },
    }


# ── Admin: registration requests ─────────────────────────────────────────────

@router.get("/admin/pending-users", response_model=list[AccountOut], dependencies=[Depends(require_admin)])
async def pending_users(db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Patient).where(Patient.is_approved.is_(False)).order_by(Patient.created_at.desc(), Patient.id)
    )
    return result.scalars().all()


@router.get("/admin/all-users", response_model=list[AccountOut], dependencies=[Depends(require_admin)])
async def all_users(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Patient).order_by(Patient.created_at.desc(), Patient.id))
    return result.scalars().all()


@router.post("/admin/approve/{patient_id}", dependencies=[Depends(require_admin)])
async def approve_user(patient_id: int, db: AsyncSession = Depends(get_db)):
    patient = await db.get(Patient, patient_id)
    if patient is None:
        raise HTTPException(status_code=404, detail="Patient not found")
    patient.is_approved = True
    await db.commit()
    return {"message": f"{patient.full_name} approved"}


@router.post("/admin/reject/{patient_id}", dependencies=[Depends(require_admin)])
async def reject_user(patient_id: int, db: AsyncSession = Depends(get_db)):
    patient = await db.get(Patient, patient_id)
    if patient is None:
        raise HTTPException(status_code=404, detail="Patient not found")
    if patient.is_approved:
        raise HTTPException(status_code=400, detail="This account is already approved")
    name = patient.full_name
    await db.delete(patient)
    await db.commit()
    return {"message": f"{name} rejected"}
