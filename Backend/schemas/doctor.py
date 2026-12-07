from typing import List, Optional

from pydantic import BaseModel, ConfigDict


class DoctorOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    doctor_id: str
    full_name: str
    specialization: str
    qualification: Optional[str] = None
    available_days: List[str] = []
    available_slots: List[str] = []
    consultation_fee: float
    rating: float
