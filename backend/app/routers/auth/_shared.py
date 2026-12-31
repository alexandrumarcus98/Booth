"""Shared routers, cookie helpers, and token utilities for authentication."""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, timedelta
from urllib.parse import urlparse

from fastapi import HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import settings
from backend.app.models import User, utcnow
from backend.app.routers._access import public_router, user_router
from backend.app.security import (
    account_email_limiter,
    create_session_token,
    get_client_ip,
    is_trusted_proxy_ip,
    resend_limiter,
    set_user_token_version,
)
from backend.app.services import auth_db

router = public_router(prefix="/api/auth", tags=["Authentication"])
verify_router = public_router(tags=["Authentication"])
_user_router = user_router(tags=["Authentication"])

_VERIFICATION_TTL_HOURS = 24
_RESET_TTL_MINUTES = 30


def hash_verification_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def set_verification_token(user: User) -> str:
    raw_token = secrets.token_urlsafe(32)
    user.verification_token_hash = hash_verification_token(raw_token)
    user.verification_expires_at = utcnow() + timedelta(hours=_VERIFICATION_TTL_HOURS)
    return raw_token


def set_reset_token(user: User) -> str:
    raw_token = secrets.token_urlsafe(32)
    user.reset_token_hash = hash_verification_token(raw_token)
    user.reset_expires_at = utcnow() + timedelta(minutes=_RESET_TTL_MINUTES)
    return raw_token


def limit_account_email(request: Request, rate_key: str, email_kind: str) -> None:
    """Allow one email per IP and address every 2 minutes, and a few per IP overall; raise 429 beyond that."""
    ip = get_client_ip(request)
    for limiter, key in ((resend_limiter, rate_key), (account_email_limiter, ip)):
        is_limited, retry_after = limiter.is_rate_limited(key)
        if is_limited:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Please wait {retry_after} seconds before requesting another {email_kind} email.",
            )
    resend_limiter.record_failure(rate_key)
    account_email_limiter.record_failure(ip)


def build_action_url(request: Request, path: str, raw_token: str) -> str:
    base_url = (settings.PUBLIC_BASE_URL or "").strip().rstrip("/")
    if not base_url:
        req_base = str(request.base_url).rstrip("/")
        parsed = urlparse(req_base)
        req_host = (parsed.hostname or "").lower()
        domain = (settings.DOMAIN or "").strip().lower()
        allowed_hosts = {"localhost", "127.0.0.1", "test"}
        if domain:
            allowed_hosts.update({domain, f"media.{domain}"})
        peer_ip = request.client.host if request.client else ""
        if req_host in {"localhost", "127.0.0.1", "test"} or (
            is_trusted_proxy_ip(peer_ip) and req_host in allowed_hosts
        ):
            base_url = req_base
        elif domain:
            base_url = f"https://media.{domain}"
        else:
            base_url = req_base
    return f"{base_url}{path}?token={raw_token}"


def build_verify_url(request: Request, raw_token: str) -> str:
    return build_action_url(request, "/verify-email", raw_token)


def issue_session_cookie(response: Response, user: User) -> None:
    token_ver = int(getattr(user, "token_version", 1) or 1)
    set_user_token_version(user.username, token_ver)
    token = create_session_token(
        user.username,
        email=user.email or "",
        role=user.role or "user",
        vault_unlocked=False,
        ver=token_ver,
    )
    response.set_cookie(
        key=settings.COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="strict",
        secure=settings.COOKIE_SECURE,
        max_age=settings.SESSION_EXPIRE_HOURS * 3600,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(
        key=settings.COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="strict",
        secure=settings.COOKIE_SECURE,
    )


async def verify_user_by_token(raw_token: str, db: AsyncSession) -> User:
    token_str = (raw_token or "").strip()
    if not token_str:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired verification link.",
        )

    token_hash = hash_verification_token(token_str)
    user = await auth_db.get_user_by_verification_token_hash(db, token_hash)
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired verification link.",
        )

    expires_at = user.verification_expires_at
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)

    if expires_at is None or expires_at < utcnow():
        user.verification_token_hash = None
        user.verification_expires_at = None
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Verification link has expired. Please request a new one.",
        )

    user.email_verified_at = utcnow()
    user.verification_token_hash = None
    user.verification_expires_at = None
    return await auth_db.commit_and_refresh_user(db, user)


async def _require_active_db_user(session: dict, db: AsyncSession) -> User:
    username = (session.get("sub") or "").strip()
    user = await auth_db.get_user_by_username(db, username)
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Account is inactive or unavailable.",
        )
    token_ver = int(session.get("ver", 1) or 1)
    db_ver = int(getattr(user, "token_version", 1) or 1)
    set_user_token_version(user.username, db_ver)
    if token_ver < db_ver:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session revoked. Please sign in again.",
        )
    return user
