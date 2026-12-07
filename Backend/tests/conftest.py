"""Test setup: a throwaway database, a logged-in client and a scripted stand-in for Groq.

By default the tests use a temporary SQLite file. To run them against
PostgreSQL instead, point TEST_DATABASE_URL at an empty database:

    TEST_DATABASE_URL=postgresql+asyncpg://user:pass@localhost:5432/voicecare_test pytest
"""
import json
import os
import sys
import tempfile
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

_tmp = tempfile.TemporaryDirectory()
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", f"sqlite+aiosqlite:///{_tmp.name}/test.db"
)
os.environ["ENV"] = "development"
os.environ["SECRET_KEY"] = "test-secret-key-that-is-long-enough-for-hs256"
os.environ["ADMIN_EMAIL"] = "admin@voicecare.com"
os.environ["ADMIN_PASSWORD"] = "admin123"
os.environ["GROQ_API_KEY"] = "test-key"
os.environ["REQUIRE_ADMIN_APPROVAL"] = "false"

import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402

from database.db import AsyncSessionLocal, Base, engine  # noqa: E402
from main import app  # noqa: E402
from models.doctor import Doctor  # noqa: E402
from models.insurance_model import InsuranceRecord  # noqa: E402
from models.patient import Patient  # noqa: E402
from routers import voice as voice_router  # noqa: E402
from services import voice_agent  # noqa: E402
from services.booking import clinic_today  # noqa: E402
from services.security import hash_password  # noqa: E402
from services.seed_data import DOCTORS, PATIENTS  # noqa: E402


@pytest_asyncio.fixture(scope="session", autouse=True)
async def database():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    async with AsyncSessionLocal() as db:
        for data in DOCTORS:
            db.add(Doctor(**data))
        for data, password in PATIENTS:
            db.add(Patient(**data, password_hash=hash_password(password), is_approved=True))
        await db.commit()
        today = clinic_today()
        db.add(InsuranceRecord(
            insurance_id="INS-001", patient_id=1, provider_name="HDFC ERGO",
            policy_number="HDFC-POL-123456", plan_name="Optima Restore", sum_insured=500000.0,
            coverage_start=today - timedelta(days=30), coverage_end=today + timedelta(days=365),
            covers_hospitalization=True, covers_outpatient=True,
        ))
        await db.commit()
    yield
    await engine.dispose()


@pytest_asyncio.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


async def login(client: AsyncClient, email: str, password: str) -> dict:
    response = await client.post("/api/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


@pytest_asyncio.fixture
async def admin(client):
    return await login(client, "admin@voicecare.com", "admin123")


@pytest_asyncio.fixture
async def rahul(client):  # patient id 1, has insurance
    return await login(client, "rahul@email.com", "rahul123")


@pytest_asyncio.fixture
async def anita(client):  # patient id 2
    return await login(client, "anita@email.com", "anita123")


def next_weekday(name: str, weeks_ahead: int = 0):
    """The next date (from tomorrow) that falls on the given weekday."""
    day = clinic_today() + timedelta(days=1)
    while day.strftime("%A") != name:
        day += timedelta(days=1)
    return day + timedelta(weeks=weeks_ahead)


# ── A scripted stand-in for the Groq client ──────────────────────────────────

def llm_text(content: str):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=None))])


def llm_tool(name: str, args: dict, call_id: str = "call_1"):
    call = SimpleNamespace(id=call_id, function=SimpleNamespace(name=name, arguments=json.dumps(args)))
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[call]))])


class FakeGroq:
    def __init__(self):
        self.script = []        # responses (or exceptions) handed out in order
        self.requests = []      # every chat request the agent sent
        self.transcript = "book me a cardiologist"
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._complete))
        self.audio = SimpleNamespace(transcriptions=SimpleNamespace(create=self._transcribe))

    async def _complete(self, **request):
        self.requests.append(request)
        item = self.script.pop(0) if self.script else llm_text("How can I help you today?")
        if isinstance(item, Exception):
            raise item
        return item

    async def _transcribe(self, **_request):
        return SimpleNamespace(text=self.transcript)


@pytest.fixture
def groq(monkeypatch):
    fake = FakeGroq()
    monkeypatch.setattr(voice_agent, "get_client", lambda: fake)
    voice_router.sessions.clear()
    return fake
