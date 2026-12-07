"""Login, permissions, patients, booking rules and insurance."""
import base64
import json
from datetime import timedelta

import jwt
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from config import settings
from conftest import login, next_weekday
from database.db import AsyncSessionLocal
from models.appointment import Appointment, AppointmentStatus
from models.insurance_model import InsuranceRecord
from services.booking import BookingError, clinic_today, normalize_time
from services.security import hash_password, needs_rehash, verify_password


# ── Login and permissions ────────────────────────────────────────────────────

async def test_api_needs_a_login(client):
    for method, path in [
        ("get", "/api/patients/"),
        ("delete", "/api/patients/2"),
        ("get", "/api/appointments/"),
        ("get", "/api/doctors/"),
        ("get", "/api/portal/my-appointments?patient_id=1"),
        ("get", "/api/insurance/patient/1"),
        ("get", "/api/auth/admin/all-users"),
        ("post", "/api/voice/session/start"),
    ]:
        response = await client.request(method, path)
        assert response.status_code == 401, f"{method} {path} -> {response.status_code}"


async def test_forged_tokens_are_rejected(client):
    old_style = base64.b64encode(json.dumps({"id": 0, "role": "admin"}).encode()).decode()
    wrong_key = jwt.encode({"sub": "0", "role": "admin"}, "x" * 40, algorithm="HS256")
    for token in (old_style, wrong_key, "garbage"):
        response = await client.get("/api/patients/", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401


async def test_patient_cannot_use_admin_pages(client, rahul):
    for method, path in [
        ("get", "/api/patients/"),
        ("delete", "/api/patients/2"),
        ("get", "/api/appointments/"),
        ("get", "/api/auth/admin/all-users"),
        ("patch", "/api/appointments/1"),
    ]:
        response = await client.request(method, path, headers=rahul, json={} if method == "patch" else None)
        assert response.status_code == 403, f"{method} {path} -> {response.status_code}"


async def test_patient_sees_only_own_records(client, rahul):
    assert (await client.get("/api/portal/my-appointments?patient_id=1", headers=rahul)).status_code == 200
    assert (await client.get("/api/portal/my-appointments", headers=rahul)).status_code == 200
    for path in (
        "/api/portal/my-appointments?patient_id=2",
        "/api/portal/my-insurance?patient_id=2",
        "/api/insurance/patient/2",
        "/api/appointments/patient/2",
    ):
        assert (await client.get(path, headers=rahul)).status_code == 403, path


async def test_admin_patient_list_has_no_password_hash(client, admin):
    response = await client.get("/api/patients/", headers=admin)
    assert response.status_code == 200
    assert len(response.json()) >= 3
    assert "password_hash" not in response.text


async def test_register_then_login(client):
    form = {
        "full_name": "Meera Nair", "email": "Meera@Example.com", "phone": "98765 43210",
        "password": "secret12", "date_of_birth": "1995-04-02", "blood_group": "", "address": "",
    }
    response = await client.post("/api/auth/register", json=form)
    assert response.status_code == 201, response.text
    assert response.json()["patient_id"].startswith("PAT-")

    headers = await login(client, "meera@example.com", "secret12")
    assert (await client.get("/api/portal/my-appointments", headers=headers)).status_code == 200

    wrong = await client.post("/api/auth/login", json={"email": "meera@example.com", "password": "nope"})
    assert wrong.status_code == 401

    again = await client.post("/api/auth/register", json=form)
    assert again.status_code == 400 and again.json()["detail"] == "Email already registered"
    same_phone = await client.post("/api/auth/register", json={**form, "email": "other@example.com"})
    assert same_phone.status_code == 400 and same_phone.json()["detail"] == "Phone number already registered"


async def test_validation_errors_are_one_readable_sentence(client):
    response = await client.post("/api/auth/register", json={
        "full_name": "X", "email": "not-an-email", "phone": "9000000009",
        "password": "secret12", "date_of_birth": "1995-04-02",
    })
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], str)

    short = await client.post("/api/auth/register", json={
        "full_name": "X", "email": "x@example.com", "phone": "9000000009",
        "password": "123", "date_of_birth": "1995-04-02",
    })
    assert short.status_code == 422 and isinstance(short.json()["detail"], str)


def test_password_hashing():
    stored = hash_password("rahul123")
    assert stored.startswith("scrypt$") and not needs_rehash(stored)
    assert verify_password("rahul123", stored)
    assert not verify_password("rahul124", stored)

    import hashlib
    legacy = "abc123:" + hashlib.sha256(b"abc123rahul123").hexdigest()   # the old "<salt>:<sha256>" format
    assert verify_password("rahul123", legacy) and needs_rehash(legacy)
    assert not verify_password("rahul123", "nonsense")


# ── Admin: patients ──────────────────────────────────────────────────────────

async def test_admin_can_add_patients_with_blank_email(client, admin):
    base = {"full_name": "Blank One", "date_of_birth": "1999-01-01", "phone": "9000000001", "email": ""}
    first = await client.post("/api/patients/", json=base, headers=admin)
    second = await client.post(
        "/api/patients/", json={**base, "full_name": "Blank Two", "phone": "9000000002"}, headers=admin
    )
    assert (first.status_code, second.status_code) == (201, 201)
    assert first.json()["email"] is None

    duplicate = await client.post("/api/patients/", json=base, headers=admin)
    assert duplicate.status_code == 400 and duplicate.json()["detail"] == "Phone number already registered"

    found = await client.get("/api/patients/search?q=Blank", headers=admin)
    assert {p["full_name"] for p in found.json()} == {"Blank One", "Blank Two"}


async def test_deleting_a_patient_removes_their_records(client, admin):
    created = await client.post("/api/patients/", headers=admin, json={
        "full_name": "To Delete", "date_of_birth": "1990-01-01", "phone": "9000000050",
    })
    patient_id = created.json()["id"]
    day = next_weekday("Tuesday", weeks_ahead=3)
    booked = await client.post("/api/appointments/", headers=admin, json={
        "patient_id": patient_id, "doctor_id": 3, "appointment_date": str(day), "appointment_time": "09:00",
    })
    assert booked.status_code == 201, booked.text
    policy = await client.post("/api/insurance/", headers=admin, json={
        "patient_id": patient_id, "provider_name": "Star", "policy_number": "DEL-1", "sum_insured": 1000,
        "coverage_start": "2026-01-01", "coverage_end": "2027-01-01",
    })
    assert policy.status_code == 201, policy.text

    assert (await client.delete(f"/api/patients/{patient_id}", headers=admin)).status_code == 200
    async with AsyncSessionLocal() as db:
        appointments = await db.execute(select(Appointment).where(Appointment.patient_id == patient_id))
        policies = await db.execute(select(InsuranceRecord).where(InsuranceRecord.patient_id == patient_id))
        assert appointments.first() is None and policies.first() is None


# ── Booking rules ────────────────────────────────────────────────────────────

async def test_booking_follows_the_doctors_schedule(client, rahul, anita):
    # Dr. Rajan Mehta (id 2): Monday/Wednesday/Friday, 10:00 10:30 11:00 15:00 15:30 16:00
    monday = next_weekday("Monday", weeks_ahead=1)
    sunday = next_weekday("Sunday", weeks_ahead=1)

    async def book(headers, patient_id, on, at):
        return await client.post("/api/portal/book-appointment", headers=headers, json={
            "patient_id": patient_id, "doctor_id": 2, "appointment_date": str(on),
            "appointment_time": at, "reason": "", "insurance_used": "",
        })

    off_day = await book(rahul, 1, sunday, "10:00")
    assert off_day.status_code == 400 and "not available on Sunday" in off_day.json()["detail"]

    no_such_slot = await book(rahul, 1, monday, "03:00")
    assert no_such_slot.status_code == 400 and "no 03:00 slot" in no_such_slot.json()["detail"]

    past = await book(rahul, 1, clinic_today() - timedelta(days=7), "10:00")
    assert past.status_code == 400 and "past" in past.json()["detail"]

    for_someone_else = await book(rahul, 2, monday, "10:00")
    assert for_someone_else.status_code == 403

    ok = await book(rahul, 1, monday, "10:00")
    assert ok.status_code == 201, ok.text
    assert ok.json()["status"] == "pending" and ok.json()["appointment_id"].startswith("APT-")

    taken = await book(anita, 2, monday, "10:00")
    assert taken.status_code == 400 and taken.json()["detail"] == "Slot already booked"

    slots = await client.get(f"/api/portal/available-slots?doctor_id=2&appointment_date={monday}", headers=anita)
    assert "10:00" not in slots.json()["slots"] and "10:30" in slots.json()["slots"]

    # Only the owner can approve, and only while it is pending.
    appt_id = ok.json()["id"]
    assert (await client.patch(f"/api/appointments/patient-approve/{appt_id}?action=approve", headers=anita)).status_code == 404
    approved = await client.patch(f"/api/appointments/patient-approve/{appt_id}?action=approve", headers=rahul)
    assert approved.status_code == 200 and approved.json()["status"] == "confirmed"
    assert (await client.patch(f"/api/appointments/patient-approve/{appt_id}?action=reject", headers=rahul)).status_code == 400


async def test_cancelled_slot_can_be_booked_again(client, admin):
    friday = next_weekday("Friday", weeks_ahead=1)
    body = {"patient_id": 3, "doctor_id": 2, "appointment_date": str(friday), "appointment_time": "15:30"}
    first = await client.post("/api/appointments/", headers=admin, json=body)
    assert first.status_code == 201, first.text

    cancelled = await client.patch(f"/api/appointments/{first.json()['id']}", headers=admin, json={"status": "cancelled"})
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"

    slots = await client.post("/api/appointments/available-slots", headers=admin,
                              json={"doctor_id": 2, "appointment_date": str(friday)})
    assert "15:30" in slots.json()["available_slots"]
    again = await client.post("/api/appointments/", headers=admin, json={**body, "patient_id": 2})
    assert again.status_code == 201, again.text

    # Un-cancelling the first one would now collide with the second.
    revive = await client.patch(f"/api/appointments/{first.json()['id']}", headers=admin, json={"status": "confirmed"})
    assert revive.status_code == 400


async def test_database_itself_blocks_a_double_booking():
    """Even if two requests slip past the application check together."""
    wednesday = next_weekday("Wednesday", weeks_ahead=2)

    def row(public_id, status):
        return Appointment(appointment_id=public_id, patient_id=1, doctor_id=2, appointment_date=wednesday,
                           appointment_time="11:00", status=status)

    async with AsyncSessionLocal() as db:
        db.add(row("APT-900001", AppointmentStatus.cancelled))
        db.add(row("APT-900002", AppointmentStatus.confirmed))
        await db.commit()   # one cancelled + one live in the same slot is fine

        db.add(row("APT-900003", AppointmentStatus.pending))
        with pytest.raises(IntegrityError):
            await db.commit()
        await db.rollback()


def test_times_are_normalised():
    assert normalize_time("9:30") == "09:30"
    assert normalize_time("09:30:00") == "09:30"
    assert normalize_time("3 pm") == "15:00"
    assert normalize_time("12:15 AM") == "00:15"
    assert normalize_time("10") == "10:00"
    for bad in ("25:00", "ten", "13 pm", ""):
        with pytest.raises(BookingError):
            normalize_time(bad)


# ── Insurance ────────────────────────────────────────────────────────────────

async def test_patient_adds_insurance_from_the_portal(client, anita, admin):
    # Exactly what the "Add Insurance" tab sends.
    payload = {
        "provider_name": "Star Health", "policy_number": "STAR-1", "plan_name": "",
        "sum_insured": 300000, "coverage_start": str(clinic_today() - timedelta(days=1)),
        "coverage_end": str(clinic_today() + timedelta(days=364)),
        "covers_hospitalization": True, "covers_outpatient": False, "patient_id": 2,
    }
    created = await client.post("/api/portal/add-insurance", json=payload, headers=anita)
    assert created.status_code == 201, created.text
    assert created.json()["insurance_id"].startswith("INS-") and created.json()["plan_name"] is None

    duplicate = await client.post("/api/portal/add-insurance", json=payload, headers=anita)
    assert duplicate.status_code == 400 and duplicate.json()["detail"] == "Policy number already exists"

    mine = await client.get("/api/portal/my-insurance?patient_id=2", headers=anita)
    assert [r["policy_number"] for r in mine.json()] == ["STAR-1"]

    verify = await client.post("/api/insurance/verify", headers=admin, json={"patient_id": 2, "policy_number": "STAR-1"})
    assert verify.json()["valid"] is True and verify.json()["provider"] == "Star Health"

    backwards = await client.post("/api/portal/add-insurance", headers=anita, json={
        **payload, "policy_number": "STAR-2", "coverage_start": "2027-01-01", "coverage_end": "2026-01-01",
    })
    assert backwards.status_code == 422 and "after the start date" in backwards.json()["detail"]


# ── Admin: Requests page ─────────────────────────────────────────────────────

async def test_requests_page_endpoints(client, admin, monkeypatch):
    everyone = await client.get("/api/auth/admin/all-users", headers=admin)
    assert everyone.status_code == 200
    assert {"id", "full_name", "email", "phone", "is_approved", "patient_id", "created_at"} <= set(everyone.json()[0])
    assert (await client.get("/api/auth/admin/pending-users", headers=admin)).json() == []

    monkeypatch.setattr(settings, "REQUIRE_ADMIN_APPROVAL", True)

    async def register(name, email, phone):
        response = await client.post("/api/auth/register", json={
            "full_name": name, "email": email, "phone": phone,
            "password": "secret12", "date_of_birth": "1992-02-02",
        })
        assert response.status_code == 201, response.text

    await register("Wait One", "wait1@example.com", "9000000101")
    await register("Wait Two", "wait2@example.com", "9000000102")

    pending = (await client.get("/api/auth/admin/pending-users", headers=admin)).json()
    assert {p["full_name"] for p in pending} == {"Wait One", "Wait Two"}
    blocked = await client.post("/api/auth/login", json={"email": "wait1@example.com", "password": "secret12"})
    assert blocked.status_code == 403 and blocked.json()["detail"] == "Account pending admin approval"

    ids = {p["full_name"]: p["id"] for p in pending}
    assert (await client.post(f"/api/auth/admin/approve/{ids['Wait One']}", headers=admin)).status_code == 200
    await login(client, "wait1@example.com", "secret12")

    assert (await client.post(f"/api/auth/admin/reject/{ids['Wait Two']}", headers=admin)).status_code == 200
    gone = await client.post("/api/auth/login", json={"email": "wait2@example.com", "password": "secret12"})
    assert gone.status_code == 401
    assert (await client.get("/api/auth/admin/pending-users", headers=admin)).json() == []
    assert (await client.post(f"/api/auth/admin/reject/{ids['Wait One']}", headers=admin)).status_code == 400
