from datetime import datetime

from sqlalchemy import JSON, ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.integrations.base import utcnow


class MoySkladConnection(Base):
    __tablename__ = "moysklad_connections"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True)
    # JSON API 1.2 access token (Bearer). It is the secret: plain text like the other connectors in
    # this prototype; must be encrypted before production.
    token: Mapped[str] = mapped_column(Text)
    # {organization, login, user_name, currency, organization_href}
    account: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
