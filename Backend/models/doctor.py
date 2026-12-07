from sqlalchemy import JSON, Column, Float, Integer, String

from database.db import Base


class Doctor(Base):
    __tablename__ = "doctors"

    id = Column(Integer, primary_key=True, index=True)
    doctor_id = Column(String(20), unique=True, index=True, nullable=False)
    full_name = Column(String(100), nullable=False)
    specialization = Column(String(100), nullable=False, index=True)
    qualification = Column(String(200), nullable=True)
    phone = Column(String(15), nullable=True)
    email = Column(String(100), nullable=True)
    available_days = Column(JSON, default=list)   # ["Monday", "Wednesday", ...]
    available_slots = Column(JSON, default=list)  # ["09:00", "09:30", ...]
    consultation_fee = Column(Float, default=500.0)
    rating = Column(Float, default=4.5)
