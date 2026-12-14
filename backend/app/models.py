from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


def utcnow() -> datetime:
    return datetime.now(UTC)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    email: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    role: Mapped[str] = mapped_column(String(32), default="user", nullable=False)  # "admin" or "user"
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    token_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    vault_pin_hash: Mapped[str | None] = mapped_column(String(256), nullable=True)
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    verification_token_hash: Mapped[str | None] = mapped_column(String(128), index=True, nullable=True)
    verification_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reset_token_hash: Mapped[str | None] = mapped_column(String(128), index=True, nullable=True)
    reset_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    passkeys: Mapped[list[UserPasskey]] = relationship(
        "UserPasskey",
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    playback_progress: Mapped[list[PlaybackProgress]] = relationship(
        "PlaybackProgress",
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class UserPasskey(Base):
    __tablename__ = "user_passkeys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    credential_id: Mapped[str] = mapped_column(String(512), unique=True, index=True, nullable=False)
    public_key: Mapped[str] = mapped_column(Text, nullable=False)
    sign_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    transports: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    device_name: Mapped[str] = mapped_column(String(128), default="Passkey", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    user: Mapped[User] = relationship("User", back_populates="passkeys")


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    username: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    event: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    detail: Mapped[str] = mapped_column(Text, default="", nullable=False)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_adult: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class GrabHistory(Base):
    __tablename__ = "grab_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    info_hash: Mapped[str | None] = mapped_column(String(128), index=True, nullable=True)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    category: Mapped[str] = mapped_column(String(64), default="Movies", nullable=False)
    indexer: Mapped[str] = mapped_column(String(128), default="Unknown", nullable=False)
    size: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    target: Mapped[str] = mapped_column(
        String(64), default="qbittorrent", nullable=False
    )  # qbittorrent, radarr, sonarr, whisparr
    status: Mapped[str] = mapped_column(
        String(64), default="grabbed", nullable=False
    )  # grabbed, downloading, completed
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class SearchLog(Base):
    __tablename__ = "search_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    query: Mapped[str] = mapped_column(String(512), nullable=False)
    category: Mapped[str] = mapped_column(String(64), default="All", nullable=False)
    parsed_filters: Mapped[str] = mapped_column(Text, default="{}", nullable=False)  # JSON string of extracted filters
    ai_used: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    result_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duration_ms: Mapped[int | None] = mapped_column(Integer, index=True, nullable=True)
    indexer_timings: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    timed_out_indexers: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class EncryptedSetting(Base):
    __tablename__ = "encrypted_settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True, index=True)
    encrypted_value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class PlaybackProgress(Base):
    __tablename__ = "playback_progress"
    __table_args__ = (UniqueConstraint("user_id", "item_id", name="uq_playback_user_item"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    item_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    position_seconds: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    duration_seconds: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    completed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    user: Mapped[User] = relationship("User", back_populates="playback_progress")


class ReleaseCache(Base):
    __tablename__ = "release_cache"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    guid: Mapped[str] = mapped_column(String(512), unique=True, index=True, nullable=False)
    normalized_title: Mapped[str] = mapped_column(String(512), index=True, nullable=False)
    indexer: Mapped[str] = mapped_column(String(128), default="Unknown", nullable=False)
    category: Mapped[str] = mapped_column(String(64), default="Other", nullable=False)
    is_adult: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), index=True, nullable=False)
    size: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    seeders: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    publish_date: Mapped[str | None] = mapped_column(String(64), nullable=True)
    payload: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    first_seen: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True, nullable=False)
    last_query: Mapped[str] = mapped_column(String(512), default="", index=True, nullable=False)
