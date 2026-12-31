from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Optional

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, false
from sqlalchemy.orm import Mapped, mapped_column

from ..core.database import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, nullable=False, index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    hashed_password: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    google_id: Mapped[Optional[str]] = mapped_column(String(255), unique=True, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc), nullable=False
    )
    is_admin: Mapped[bool] = mapped_column(default=False, nullable=False)
    # Part of every login token, so raising it signs the user out everywhere
    token_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)

    # Library membership
    full_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    roll_no: Mapped[Optional[str]] = mapped_column(String(50), unique=True, nullable=True, index=True)
    phone: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    category_id: Mapped[Optional[int]] = mapped_column(ForeignKey("member_categories.id"), nullable=True)
    expires_on: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    is_blocked: Mapped[bool] = mapped_column(default=False, server_default=false(), nullable=False)

    @property
    def member_no(self) -> str:
        """The number on the member's card."""
        return f"M{self.id:05d}"
