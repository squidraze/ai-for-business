"""Tables of the Telegram Business bot integration (prefix `telegram_bot_`).

Datetimes are stored as naive UTC (SQLite keeps no tzinfo); client.py converts
on the way in and out. Every per-user table has `user_id` with ON DELETE
CASCADE, so the account-deletion sweep (app.lib.user_data) reaches it.
"""

from datetime import datetime

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

USER_FK = "users.id"


class TelegramBotLink(Base):
    """One Telegram account <-> one app user (made by /start <token>)."""

    __tablename__ = "telegram_bot_links"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey(USER_FK, ondelete="CASCADE"), unique=True, index=True)
    tg_user_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    account: Mapped[dict] = mapped_column(JSON, default=dict)  # {id, first_name, last_name, username}
    language: Mapped[str | None] = mapped_column(String(8), nullable=True)
    linked_at: Mapped[datetime] = mapped_column(DateTime)


class TelegramBotLinkToken(Base):
    """A one-time deep-link token (only its sha256 is stored), at most one per user."""

    __tablename__ = "telegram_bot_link_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey(USER_FK, ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class TelegramBotPrefs(Base):
    """Per-Telegram-user bot preferences (the /language choice), also for users who aren't linked yet."""

    __tablename__ = "telegram_bot_prefs"

    tg_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    language: Mapped[str] = mapped_column(String(8))


class TelegramBotConnection(Base):
    """A business connection. `user_id` is NULL for an orphan (the owner hasn't linked the app yet)."""

    __tablename__ = "telegram_bot_connections"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_connection_id: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    tg_user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey(USER_FK, ondelete="CASCADE"), nullable=True, index=True
    )
    user_chat_id: Mapped[int] = mapped_column(BigInteger)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    rights: Mapped[dict] = mapped_column(JSON, default=dict)
    connected_at: Mapped[datetime] = mapped_column(DateTime)
    updated_at: Mapped[datetime] = mapped_column(DateTime)


class TelegramBotChat(Base):
    __tablename__ = "telegram_bot_chats"
    __table_args__ = (UniqueConstraint("user_id", "chat_id", name="uq_telegram_bot_chats_user_chat"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey(USER_FK, ondelete="CASCADE"), index=True)
    chat_id: Mapped[int] = mapped_column(BigInteger)
    title: Mapped[str] = mapped_column(String(255), default="")
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_incoming_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class TelegramBotMessage(Base):
    __tablename__ = "telegram_bot_messages"
    __table_args__ = (
        UniqueConstraint("user_id", "chat_id", "message_id", name="uq_telegram_bot_messages_user_chat_msg"),
        Index("ix_telegram_bot_messages_user_chat_date", "user_id", "chat_id", "date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey(USER_FK, ondelete="CASCADE"), index=True)
    chat_id: Mapped[int] = mapped_column(BigInteger)
    message_id: Mapped[int] = mapped_column(Integer)
    business_connection_id: Mapped[str] = mapped_column(String(128))
    out: Mapped[bool] = mapped_column(Boolean, default=False)
    text: Mapped[str] = mapped_column(Text, default="")
    date: Mapped[datetime] = mapped_column(DateTime, index=True)
    sender_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    media: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reply_to_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
