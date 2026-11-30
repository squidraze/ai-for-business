from datetime import datetime

from sqlalchemy import JSON, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.integrations.base import utcnow


class GoogleSheetsConnection(Base):
    """One Google account per user, separate from the Gmail connection (own consent, own tokens)."""

    __tablename__ = "google_sheets_connections"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # {access_token, refresh_token, expires_at (unix), scope, token_type} — the secret (plain text, like the
    # other connectors in this prototype; must be encrypted before production)
    token: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
