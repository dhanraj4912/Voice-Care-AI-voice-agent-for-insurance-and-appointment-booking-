from sqlalchemy import Boolean, Column, Date, Float, ForeignKey, Integer, String

from database.db import Base


class InsuranceRecord(Base):
    __tablename__ = "insurance_records"

    id = Column(Integer, primary_key=True, index=True)
    insurance_id = Column(String(30), unique=True, index=True, nullable=False)
    patient_id = Column(Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True)
    provider_name = Column(String(100), nullable=False)
    policy_number = Column(String(50), unique=True, nullable=False)
    plan_name = Column(String(100), nullable=True)
    sum_insured = Column(Float, nullable=False)
    premium_amount = Column(Float, nullable=True)
    coverage_start = Column(Date, nullable=False)
    coverage_end = Column(Date, nullable=False)
    covers_hospitalization = Column(Boolean, nullable=False, default=True)
    covers_outpatient = Column(Boolean, nullable=False, default=False)
    is_active = Column(Boolean, nullable=False, default=True)
