"""All settings in one place, read from environment variables.

In development a `.env` file inside Backend/ is loaded automatically.
See `.env.example` for every variable.
"""
import os

from dotenv import load_dotenv

load_dotenv()

_DEV_SECRET = "dev-only-secret-key-change-me-before-deploying-0000"


def _csv(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def _bool(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _database_url(url: str) -> str:
    """Accept plain postgres URLs and point them at the async driver."""
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+asyncpg://" + url[len(prefix):]
    return url


class Settings:
    ENV: str = os.getenv("ENV", "development").strip().lower()

    DATABASE_URL: str = _database_url(
        os.getenv("DATABASE_URL", "sqlite+aiosqlite:///./voicecare.db")
    )

    SECRET_KEY: str = os.getenv("SECRET_KEY", "")
    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "1440"))

    ADMIN_EMAIL: str = os.getenv("ADMIN_EMAIL", "admin@voicecare.com").strip().lower()
    ADMIN_PASSWORD: str = os.getenv("ADMIN_PASSWORD", "")

    # New registrations can log in immediately unless this is switched on.
    REQUIRE_ADMIN_APPROVAL: bool = _bool(os.getenv("REQUIRE_ADMIN_APPROVAL", "false"))

    GROQ_API_KEY: str = os.getenv("GROQ_API_KEY", "")
    GROQ_CHAT_MODEL: str = os.getenv("GROQ_CHAT_MODEL", "openai/gpt-oss-120b")
    GROQ_STT_MODEL: str = os.getenv("GROQ_STT_MODEL", "whisper-large-v3")

    CORS_ORIGINS: list[str] = _csv(
        os.getenv("CORS_ORIGINS", "http://localhost:5173,http://localhost:3000")
    )

    # "Today", "tomorrow" and past-date checks all use the clinic's clock.
    CLINIC_TIMEZONE: str = os.getenv("CLINIC_TIMEZONE", "Asia/Kolkata")

    @property
    def is_production(self) -> bool:
        return self.ENV == "production"

    def validate(self) -> None:
        """Fill in development defaults; refuse to start production half-configured."""
        if self.is_production:
            problems = []
            if len(self.SECRET_KEY) < 32:
                problems.append("SECRET_KEY must be set (at least 32 characters)")
            if not self.ADMIN_PASSWORD:
                problems.append("ADMIN_PASSWORD must be set")
            if not self.GROQ_API_KEY:
                problems.append("GROQ_API_KEY must be set")
            if problems:
                raise RuntimeError("Production settings are incomplete: " + "; ".join(problems))
            return

        if not self.SECRET_KEY:
            self.SECRET_KEY = _DEV_SECRET
        if not self.ADMIN_PASSWORD:
            self.ADMIN_PASSWORD = "admin123"


settings = Settings()
settings.validate()
