"""Small helpers shared by the request schemas."""
import re
from typing import Optional

_PHONE = re.compile(r"^\+?\d{7,15}$")


def blank_to_none(value):
    """Forms send '' for fields left empty; store those as NULL."""
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


def clean_phone(value: str) -> str:
    phone = re.sub(r"[\s\-()]", "", value or "")
    if not _PHONE.match(phone):
        raise ValueError("Enter a valid phone number (7 to 15 digits)")
    return phone


def clean_email(value: Optional[str]) -> Optional[str]:
    value = blank_to_none(value)
    return value.lower() if value else None
