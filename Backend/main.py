import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from config import settings
from database.db import init_db
from routers import appointments, auth, doctors, insurance, patient_portal, patients, voice

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    yield


app = FastAPI(
    title="VoiceCare AI API",
    version="1.0.0",
    lifespan=lifespan,
    # The interactive API docs are a development aid; keep them off the public site.
    docs_url=None if settings.is_production else "/docs",
    redoc_url=None,
    openapi_url=None if settings.is_production else "/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, error: RequestValidationError):
    """Return one readable sentence; the frontend shows `detail` as plain text."""
    first = error.errors()[0]
    field = str(first["loc"][-1]).replace("_", " ") if first.get("loc") else "input"
    message = first.get("msg", "Invalid value")
    if message.startswith("Value error, "):
        message = message[len("Value error, "):]
    else:
        message = f"{field.capitalize()}: {message}"
    return JSONResponse(status_code=422, content={"detail": message})


app.include_router(auth.router,           prefix="/api/auth",         tags=["Auth"])
app.include_router(patients.router,       prefix="/api/patients",     tags=["Patients"])
app.include_router(doctors.router,        prefix="/api/doctors",      tags=["Doctors"])
app.include_router(appointments.router,   prefix="/api/appointments", tags=["Appointments"])
app.include_router(insurance.router,      prefix="/api/insurance",    tags=["Insurance"])
app.include_router(patient_portal.router, prefix="/api/portal",       tags=["Patient Portal"])
app.include_router(voice.router,          prefix="/api/voice",        tags=["Voice"])


@app.get("/")
async def root():
    return {"message": "VoiceCare AI is running"}


@app.get("/api/health")
async def health():
    return {"status": "ok"}
