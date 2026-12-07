import logging
import time
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from database.db import get_db
from models.patient import Patient
from services.security import CurrentUser, get_current_user
from services.voice_agent import AgentSession, AgentUnavailable, VoiceAgent, transcribe_audio

logger = logging.getLogger("voicecare.voice")
router = APIRouter()

# Conversations live in memory, so run the API as a single process.
# They are dropped after 30 idle minutes; the oldest goes first if the store fills up.
SESSION_TTL_SECONDS = 30 * 60
MAX_SESSIONS = 500
MAX_AUDIO_BYTES = 10 * 1024 * 1024
sessions: dict[str, AgentSession] = {}

AI_UNAVAILABLE = HTTPException(status_code=503, detail="Voice AI is not configured on the server")


class ChatRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)
    message: str = Field(min_length=1, max_length=2000)


def _purge_sessions() -> None:
    cutoff = time.monotonic() - SESSION_TTL_SECONDS
    for session_id in [sid for sid, session in sessions.items() if session.last_used < cutoff]:
        del sessions[session_id]
    while len(sessions) >= MAX_SESSIONS:
        del sessions[min(sessions, key=lambda sid: sessions[sid].last_used)]


def _owner(user: CurrentUser) -> str:
    return f"{user.role}:{user.id}"


def _session_for(session_id: str, user: CurrentUser) -> AgentSession:
    """The caller's session, recreated if it expired or belongs to someone else."""
    session = sessions.get(session_id)
    if session is None or session.owner != _owner(user):
        _purge_sessions()
        session = AgentSession(owner=_owner(user), patient_id=None if user.is_admin else user.id)
        sessions[session_id] = session
    return session


@router.post("/session/start")
async def start_session(
    patient_id: Optional[int] = Query(None),
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # A patient's conversation is always about that patient; only the admin may pick one.
    if not user.is_admin:
        patient_id = user.id
    elif patient_id is not None and await db.get(Patient, patient_id) is None:
        raise HTTPException(status_code=404, detail="Patient not found")

    _purge_sessions()
    session_id = str(uuid.uuid4())
    session = AgentSession(owner=_owner(user), patient_id=patient_id)
    sessions[session_id] = session
    try:
        result = await VoiceAgent(db, session).chat("Hello, I just connected to VoiceCare.")
    except AgentUnavailable:
        sessions.pop(session_id, None)
        raise AI_UNAVAILABLE
    return {"session_id": session_id, "greeting": result["response"]}


@router.post("/chat")
async def text_chat(
    data: ChatRequest,
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    session = _session_for(data.session_id, user)
    try:
        result = await VoiceAgent(db, session).chat(data.message.strip())
    except AgentUnavailable:
        raise AI_UNAVAILABLE
    return {"session_id": data.session_id, "response": result["response"], "tools": result["tools"]}


@router.post("/voice-chat")
async def voice_chat(
    session_id: str = Query(..., min_length=1, max_length=64),
    audio: UploadFile = File(...),
    user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    audio_bytes = await audio.read(MAX_AUDIO_BYTES + 1)
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail="Recording is too long. Keep it under a minute.")
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="The recording was empty")

    try:
        transcript = await transcribe_audio(audio_bytes, audio.filename or "recording.webm")
    except AgentUnavailable:
        raise AI_UNAVAILABLE
    except Exception as error:
        logger.error("Transcription failed (%s: %s)", type(error).__name__, error)
        raise HTTPException(status_code=502, detail="Could not understand the recording. Please try again.")

    if not transcript:
        return {
            "session_id": session_id,
            "transcript": "",
            "response": "I couldn't hear anything. Please try again.",
            "tools": [],
        }

    session = _session_for(session_id, user)
    try:
        result = await VoiceAgent(db, session).chat(transcript)
    except AgentUnavailable:
        raise AI_UNAVAILABLE
    return {
        "session_id": session_id,
        "transcript": transcript,
        "response": result["response"],
        "tools": result["tools"],
    }


@router.delete("/session/{session_id}")
async def end_session(session_id: str, user: CurrentUser = Depends(get_current_user)):
    session = sessions.get(session_id)
    if session is not None and session.owner == _owner(user):
        del sessions[session_id]
    return {"message": "Session ended"}
