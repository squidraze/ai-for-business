from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.integrations.base import utcnow


class EskizConnection(Base):
    __tablename__ = "eskiz_connections"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True)
    # The Eskiz account login. The password is kept because the API token expires (~30 days)
    # and a refresh may fail; then we log in again. Prototype: plain text, like other integrations' secrets.
    email: Mapped[str] = mapped_column(String(320))
    password: Mapped[str] = mapped_column(Text)
    token: Mapped[str | None] = mapped_column(Text, nullable=True)
    token_issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    account: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # {email, name, balance, status}
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
