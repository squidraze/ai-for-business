from datetime import datetime

from sqlalchemy import JSON, ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.integrations.base import utcnow


class RetailcrmConnection(Base):
    __tablename__ = "retailcrm_connections"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True)
    base_url: Mapped[str] = mapped_column(Text)  # https://<name>.retailcrm.ru (scheme + host only)
    api_key: Mapped[str] = mapped_column(Text)  # the secret; stored like Bitrix24's webhook (prototype: plain text)
    account: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # {host, sites, scopes}
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
