from __future__ import annotations

from decimal import Decimal
from pathlib import Path

# pyrefly: ignore [missing-import]
from pydantic_settings import BaseSettings, SettingsConfigDict


# Everything that must survive a restart or a new deployment
DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"


class Settings(BaseSettings):
    # PostgreSQL connection (used when DATABASE_URL is not set)
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5433
    POSTGRES_USER: str = "postgres"
    POSTGRES_PASSWORD: str = "12345"
    POSTGRES_DB: str = "Testing"

    # Override everything with a full DSN (used by tests via os.environ)
    DATABASE_URL: str = ""

    # Redis connection (defaulting to localhost for dev, redis inside docker)
    REDIS_URL: str = "redis://localhost:6379/0"

    # Shows how well the assistant searched under each answer. Costs one more AI request per answer
    DEVELOPER_MODE: bool = False

    # JWT. Left empty, a random key is created in the data folder (see security.py)
    SECRET_KEY: str = ""
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60

    # Days a returned copy is kept for the next member in the hold queue
    HOLD_PICKUP_DAYS: int = 7
    LIBRARY_NAME: str = "Kitabdar"
    LIBRARY_CODE: str = "MAIN"       # of this library or branch in Koha, for exported records
    CURRENCY: str = "Rs"
    # Charged for a lost book whose own price was not entered
    DEFAULT_BOOK_PRICE: Decimal = Decimal("1000")
    LOST_PROCESSING_FEE: Decimal = Decimal("500")

    # Reminder emails to members, sent with the SMTP account below
    SEND_REMINDERS: bool = True
    REMIND_DAYS_BEFORE_DUE: int = 2
    OVERDUE_REMINDER_DAYS: int = 7   # days between two emails about the same overdue book
    SITE_URL: str = ""               # for the link in the emails

    # AI provider: a Cerebras key, despite the name
    GROQ_API_KEY: str = ""
    AI_MODEL: str = "qwen-3.8-27b"
    # Thinking counts towards the length limit of an answer, so short answers would come back empty
    AI_REASONING_EFFORT: str = "none"

    # Notion MCP
    NOTION_API_TOKEN: str = ""

    # Google OAuth
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""
    GOOGLE_REDIRECT_URI: str = "http://localhost:8000/auth/google/callback"

    # Email / SMTP (for daily reports and reminders)
    SMTP_HOST: str = "smtp.gmail.com"
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""          # Gmail app password (not your login password)
    SMTP_FROM: str = "support@mychatbot.codes"
    REPORT_EMAIL_TO: str = ""        # where to send the daily report

    @property
    def reminders_on(self) -> bool:
        return self.SEND_REMINDERS and bool(self.SMTP_USER)

    @property
    def ai_model_args(self) -> dict[str, str]:
        """Which model to use, for every request to the AI provider."""
        return {"model": self.AI_MODEL, "reasoning_effort": self.AI_REASONING_EFFORT}

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
