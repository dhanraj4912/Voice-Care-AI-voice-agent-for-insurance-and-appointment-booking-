from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from database.db import get_db
from models.appointment import Appointment, AppointmentStatus
from models.doctor import Doctor
from schemas.appointment import AppointmentCreate, AppointmentOut, AppointmentUpdate, SlotRequest
from services.booking import BookingError, create_appointment, free_slots
from services.security import CurrentUser, get_current_user, own_patient_id, require_admin

router = APIRouter()


@router.get("/", response_model=list[AppointmentOut], dependencies=[Depends(require_admin)])
async def list_appointments(db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Appointment).order_by(Appointment.created_at.desc(), Appointment.id.desc())
    )
    return result.scalars().all()


@router.get("/patient/{patient_id}", response_model=list[AppointmentOut])
async def appointments_by_patient(
    patient_id: int,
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


@router.post("/available-slots", dependencies=[Depends(get_current_user)])
async def get_available_slots(data: SlotRequest, db: AsyncSession = Depends(get_db)):
    doctor = await db.get(Doctor, data.doctor_id)
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor not found")
    slots, reason = await free_slots(db, doctor, data.appointment_date)
    response = {"available_slots": slots, "doctor": doctor.full_name, "date": str(data.appointment_date)}
    if reason:
        response["message"] = reason
    return response


@router.post("/", response_model=AppointmentOut, status_code=201)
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


# Keep this route above "/{appt_id}" so "patient-approve" is not read as an id.
@router.patch("/patient-approve/{appt_id}")
async def patient_approve_appointment(
    appt_id: int,
    action: str = Query(..., description="'approve' or 'reject'"),
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="Action must be 'approve' or 'reject'")

    appt = await db.get(Appointment, appt_id)
    if not appt or (not user.is_admin and appt.patient_id != user.id):
        raise HTTPException(status_code=404, detail="Appointment not found")
    if appt.status != AppointmentStatus.pending:
        raise HTTPException(status_code=400, detail=f"Appointment is already {appt.status.value}")

    appt.status = AppointmentStatus.confirmed if action == "approve" else AppointmentStatus.cancelled
    await db.commit()
    await db.refresh(appt)
    return {
        "message": f"Appointment {action}d successfully",
        "status": appt.status,
        "appointment_id": appt.appointment_id,
    }


@router.patch("/{appt_id}", response_model=AppointmentOut, dependencies=[Depends(require_admin)])
async def update_appointment(appt_id: int, data: AppointmentUpdate, db: AsyncSession = Depends(get_db)):
    appt = await db.get(Appointment, appt_id)
    if not appt:
        raise HTTPException(status_code=404, detail="Appointment not found")
    for field, value in data.model_dump(exclude_none=True).items():
        setattr(appt, field, value)
    try:
        await db.commit()
    except IntegrityError:
        # e.g. un-cancelling an appointment whose slot has since been given away
        await db.rollback()
        raise HTTPException(status_code=400, detail="That slot is now taken by another appointment")
    await db.refresh(appt)
    return appt
