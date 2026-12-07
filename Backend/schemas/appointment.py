from datetime import date
from typing import Optional

from pydantic import BaseModel, ConfigDict, field_validator

from models.appointment import AppointmentStatus
from schemas.common import blank_to_none


class AppointmentCreate(BaseModel):
    patient_id: int
    doctor_id: int
    appointment_date: date
    appointment_time: str
    reason: Optional[str] = None
    insurance_used: Optional[str] = None

    @field_validator("reason", "insurance_used", mode="before")
    @classmethod
    def _blank(cls, value):
        return blank_to_none(value)


class AppointmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    appointment_id: str
    patient_id: int
    doctor_id: int
    appointment_date: date
    appointment_time: str
    status: AppointmentStatus
    reason: Optional[str] = None
    notes: Optional[str] = None
    insurance_used: Optional[str] = None


class AppointmentUpdate(BaseModel):
    status: Optional[AppointmentStatus] = None
    notes: Optional[str] = None


class SlotRequest(BaseModel):
    doctor_id: int
    appointment_date: date
