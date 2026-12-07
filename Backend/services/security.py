"""Password hashing, login tokens and the permission checks used by every router."""
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from config import settings

# ── Passwords ────────────────────────────────────────────────────────────────
# scrypt is deliberately slow and memory-hungry, which is what makes stolen
# hashes expensive to crack. Stored as: scrypt$<salt hex>$<hash hex>
_SCRYPT = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        if stored.startswith("scrypt$"):
            _, salt_hex, digest_hex = stored.split("$")
            digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), **_SCRYPT)
            return hmac.compare_digest(digest.hex(), digest_hex)
        # Older accounts were stored as "<salt>:<sha256 hex>".
        salt, digest_hex = stored.split(":", 1)
        digest = hashlib.sha256(f"{salt}{password}".encode()).hexdigest()
        return hmac.compare_digest(digest, digest_hex)
    except (ValueError, AttributeError):
        return False


def needs_rehash(stored: str) -> bool:
    return not stored.startswith("scrypt$")


# ── Tokens ───────────────────────────────────────────────────────────────────
ALGORITHM = "HS256"


def create_access_token(user_id: int, role: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "role": role,
        "iat": now,
        "exp": now + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=ALGORITHM)


@dataclass(frozen=True)
class CurrentUser:
    id: int      # patients.id for a patient, 0 for the admin
    role: str    # "admin" or "patient"

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


_bearer = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> CurrentUser:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Please log in again",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None:
        raise unauthorized
    try:
        payload = jwt.decode(credentials.credentials, settings.SECRET_KEY, algorithms=[ALGORITHM])
        user = CurrentUser(id=int(payload["sub"]), role=payload["role"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise unauthorized
    if user.role not in ("admin", "patient"):
        raise unauthorized
    return user


def require_admin(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required")
    return user


def own_patient_id(user: CurrentUser, requested: int | None) -> int:
    """Return the patient id this request may act on.

    A patient can only ever act on their own record, whatever id the request
    carries. The admin acts on whichever patient they name.
    """
    if user.is_admin:
        if requested is None:
            raise HTTPException(status_code=400, detail="patient_id is required")
        return requested
    if requested is not None and requested != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You can only access your own records")
    return user.id
