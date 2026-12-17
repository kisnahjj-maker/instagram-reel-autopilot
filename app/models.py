"""Database models. Every user-owned row carries user_id for isolation."""
from __future__ import annotations

import datetime as dt
from typing import Any, Optional

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)

    sessions: Mapped[list["UserSession"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    briefs: Mapped[list["Brief"]] = relationship(back_populates="user", cascade="all, delete-orphan")


class UserSession(Base):
    __tablename__ = "sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    csrf_token: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime, nullable=False)
    ip: Mapped[Optional[str]] = mapped_column(String(64))
    user_agent: Mapped[Optional[str]] = mapped_column(String(255))

    user: Mapped[User] = relationship(back_populates="sessions")


class Brief(Base):
    __tablename__ = "briefs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    price: Mapped[Optional[str]] = mapped_column(String(60))
    cta: Mapped[Optional[str]] = mapped_column(String(120))
    image_path: Mapped[Optional[str]] = mapped_column(String(500))  # storage-relative
    template: Mapped[str] = mapped_column(String(30), default="bold")  # bold|spotlight|countdown|beforeafter
    duration_seconds: Mapped[int] = mapped_column(Integer, default=20)
    music: Mapped[bool] = mapped_column(Boolean, default=False)
    pre_approved: Mapped[bool] = mapped_column(Boolean, default=False)  # explicit opt-in for auto mode
    status: Mapped[str] = mapped_column(String(20), default="active")  # active|archived
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    user: Mapped[User] = relationship(back_populates="briefs")
    reels: Mapped[list["Reel"]] = relationship(back_populates="brief", cascade="all, delete-orphan")


class Reel(Base):
    __tablename__ = "reels"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    brief_id: Mapped[int] = mapped_column(ForeignKey("briefs.id", ondelete="CASCADE"), index=True)
    video_path: Mapped[Optional[str]] = mapped_column(String(500))  # storage-relative
    caption: Mapped[str] = mapped_column(Text, default="")
    hashtags: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="rendering", index=True)
    # rendering|ready|publishing|published|failed
    error: Mapped[Optional[str]] = mapped_column(Text)
    template: Mapped[str] = mapped_column(String(30), default="bold")
    duration_seconds: Mapped[int] = mapped_column(Integer, default=20)
    resolution: Mapped[Optional[str]] = mapped_column(String(20))
    ig_media_id: Mapped[Optional[str]] = mapped_column(String(64))
    published_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    brief: Mapped[Brief] = relationship(back_populates="reels")
    attempts: Mapped[list["PublishAttempt"]] = relationship(
        back_populates="reel", cascade="all, delete-orphan"
    )
    snapshots: Mapped[list["InsightSnapshot"]] = relationship(
        back_populates="reel", cascade="all, delete-orphan"
    )


class PublishAttempt(Base):
    """Append-only-ish log of publish attempts. Unique idempotency_key => no double-post."""

    __tablename__ = "publish_attempts"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_publish_idem"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reel_id: Mapped[int] = mapped_column(ForeignKey("reels.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="pending", index=True)
    # pending|blocked_kill_switch|creating_container|container_created|polling|
    # publishing|published|failed
    container_id: Mapped[Optional[str]] = mapped_column(String(64))
    ig_media_id: Mapped[Optional[str]] = mapped_column(String(64))
    error: Mapped[Optional[str]] = mapped_column(Text)
    step_log: Mapped[Optional[list[Any]]] = mapped_column(JSON, default=list)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    reel: Mapped[Reel] = relationship(back_populates="attempts")


class InstagramConnection(Base):
    __tablename__ = "instagram_connections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True
    )
    fb_user_id: Mapped[Optional[str]] = mapped_column(String(64))
    page_id: Mapped[Optional[str]] = mapped_column(String(64))
    page_name: Mapped[Optional[str]] = mapped_column(String(255))
    ig_user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    ig_username: Mapped[Optional[str]] = mapped_column(String(120))
    account_type: Mapped[Optional[str]] = mapped_column(String(40))
    access_token_enc: Mapped[str] = mapped_column(Text, nullable=False)  # Fernet-encrypted
    token_expires_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime)
    scopes: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class InsightSnapshot(Base):
    __tablename__ = "insight_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reel_id: Mapped[int] = mapped_column(ForeignKey("reels.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    reach: Mapped[Optional[int]] = mapped_column(Integer)
    impressions: Mapped[Optional[int]] = mapped_column(Integer)
    likes: Mapped[Optional[int]] = mapped_column(Integer)
    comments: Mapped[Optional[int]] = mapped_column(Integer)
    saves: Mapped[Optional[int]] = mapped_column(Integer)
    shares: Mapped[Optional[int]] = mapped_column(Integer)
    raw: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON)
    fetched_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)

    reel: Mapped[Reel] = relationship(back_populates="snapshots")


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # render|publish|insights
    target_id: Mapped[Optional[int]] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued|running|done|failed
    error: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
