from datetime import date, datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from schemas.common import blank_to_none, clean_email, clean_phone


class PatientCreate(BaseModel):
    full_name: str = Field(min_length=1, max_length=100)
    date_of_birth: date
    phone: str
    email: Optional[EmailStr] = None
    blood_group: Optional[str] = Field(default=None, max_length=5)
    address: Optional[str] = None
    medical_history: Optional[str] = None
    allergies: Optional[str] = None
    emergency_contact: Optional[str] = Field(default=None, max_length=100)

    @field_validator("full_name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Name is required")
        return value

    @field_validator("phone")
    @classmethod
    def _phone(cls, value: str) -> str:
        return clean_phone(value)

    @field_validator("email", mode="before")
    @classmethod
    def _email(cls, value):
        return clean_email(value)

    @field_validator("blood_group", "address", "medical_history", "allergies", "emergency_contact", mode="before")
    @classmethod
    def _blank(cls, value):
        return blank_to_none(value)

    @field_validator("date_of_birth")
    @classmethod
    def _dob(cls, value: date) -> date:
        if value > date.today():
            raise ValueError("Date of birth cannot be in the future")
        return value


class PatientOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    patient_id: str
    full_name: str
    date_of_birth: date
    phone: str
    email: Optional[str] = None
    blood_group: Optional[str] = None
    address: Optional[str] = None
    medical_history: Optional[str] = None
    allergies: Optional[str] = None
    emergency_contact: Optional[str] = None
    created_at: Optional[datetime] = None


class AccountOut(BaseModel):
    """What the admin Requests page lists for each registered patient."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    patient_id: str
    full_name: str
    email: Optional[str] = None
    phone: str
    is_approved: bool
    created_at: Optional[datetime] = None
