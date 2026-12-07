"""Endpoints behind the patient portal. A patient only ever sees their own data."""
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.db import get_db
from models.appointment import Appointment, AppointmentStatus
from models.doctor import Doctor
from models.insurance_model import InsuranceRecord
from schemas.appointment import AppointmentCreate, AppointmentOut
from schemas.insurance import InsuranceCreate, InsuranceOut
from services.booking import BookingError, create_appointment, free_slots
from services.insurance import InsuranceError, add_insurance
from services.security import CurrentUser, get_current_user, own_patient_id

router = APIRouter()


@router.get("/my-appointments", response_model=list[AppointmentOut])
async def my_appointments(
    patient_id: Optional[int] = None,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    patient_id = own_patient_id(user, patient_id)
    result = await db.execute(
        select(Appointment)
        .where(Appointment.patient_id == patient_id)
        .order_by(Appointment.created_at.desc(), Appointment.id.desc())
    )
    return result.scalars().all()


@router.get("/my-insurance", response_model=list[InsuranceOut])
async def my_insurance(
    patient_id: Optional[int] = None,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    patient_id = own_patient_id(user, patient_id)
    result = await db.execute(
        select(InsuranceRecord).where(InsuranceRecord.patient_id == patient_id).order_by(InsuranceRecord.id)
    )
    return result.scalars().all()


@router.get("/available-slots", dependencies=[Depends(get_current_user)])
async def available_slots(doctor_id: int, appointment_date: date, db: AsyncSession = Depends(get_db)):
    doctor = await db.get(Doctor, doctor_id)
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor not found")
    slots, reason = await free_slots(db, doctor, appointment_date)
    response = {"slots": slots}
    if reason:
        response["message"] = reason
    return response


@router.post("/book-appointment", response_model=AppointmentOut, status_code=201)
async def book_appointment(
    data: AppointmentCreate,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    patient_id = own_patient_id(user, data.patient_id)
    try:
        return await create_appointment(
            db,
            patient_id=patient_id,
            doctor_id=data.doctor_id,
            appointment_date=data.appointment_date,
            appointment_time=data.appointment_time,
            reason=data.reason,
            insurance_used=data.insurance_used,
            status=AppointmentStatus.pending,
        )
    except BookingError as error:
        raise HTTPException(status_code=400, detail=str(error))


@router.post("/add-insurance", response_model=InsuranceOut, status_code=201)
async def add_my_insurance(
    data: InsuranceCreate,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    patient_id = own_patient_id(user, data.patient_id)
    try:
        return await add_insurance(db, patient_id, data)
    except InsuranceError as error:
        raise HTTPException(status_code=400, detail=str(error))
