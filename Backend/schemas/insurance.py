from datetime import date
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from schemas.common import blank_to_none


class InsuranceCreate(BaseModel):
    patient_id: int
    provider_name: str = Field(min_length=1, max_length=100)
    policy_number: str = Field(min_length=1, max_length=50)
    plan_name: Optional[str] = Field(default=None, max_length=100)
    sum_insured: float = Field(gt=0)
    premium_amount: Optional[float] = Field(default=None, ge=0)
    coverage_start: date
    coverage_end: date
    covers_hospitalization: bool = True
    covers_outpatient: bool = False

    @field_validator("provider_name", "policy_number")
    @classmethod
    def _required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("This field is required")
        return value

    @field_validator("plan_name", mode="before")
    @classmethod
    def _blank(cls, value):
        return blank_to_none(value)

    @model_validator(mode="after")
    def _dates(self):
        if self.coverage_end < self.coverage_start:
            raise ValueError("Coverage end date must be after the start date")
        return self


class InsuranceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    insurance_id: str
    patient_id: int
    provider_name: str
    policy_number: str
    plan_name: Optional[str] = None
    sum_insured: float
    premium_amount: Optional[float] = None
    coverage_start: date
    coverage_end: date
    covers_hospitalization: bool
    covers_outpatient: bool
    is_active: bool


class InsuranceVerify(BaseModel):
    patient_id: int
    policy_number: str
