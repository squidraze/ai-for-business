from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.integrations.base import utcnow


class BillzConnection(Base):
    __tablename__ = "billz_connections"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True)
    # The integration secret key the user created in BILLZ — the long-lived secret, used to log in again.
    secret_token: Mapped[str] = mapped_column(Text)
    access_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    # One-time: reusing a spent refresh token revokes the whole session (see client.py).
    refresh_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    access_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    refresh_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    account: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # {company_name, shops_count}
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
