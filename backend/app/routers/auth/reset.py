"""Password reset request and confirmation endpoints."""

from __future__ import annotations

from datetime import UTC

from fastapi import BackgroundTasks, Depends, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.database import AsyncSessionLocal, get_db
from backend.app.models import utcnow
from backend.app.routers.auth._shared import (
    build_action_url,
    clear_session_cookie,
    hash_verification_token,
    limit_account_email,
    router,
    set_reset_token,
)
from backend.app.schemas import (
    ForgotPasswordRequest,
    ResetPasswordRequest,
    StatusMessageResponse,
    SuccessMessageResponse,
)
from backend.app.security import (
    get_client_ip,
    hash_secret,
    set_user_token_version,
)
from backend.app.services import auth_db
from backend.app.services.audit import audit_detail, audit_event


async def _send_reset_if_account_exists(request: Request, email: str) -> None:
    """Runs after the response, so its timing doesn't depend on whether the account exists."""
    from backend.app.routers import auth as auth_pkg

    async with AsyncSessionLocal() as db:
        user = await auth_db.get_user_by_email(db, email)
        if not user or not user.is_active:
            return
        raw_token = set_reset_token(user)
        await db.commit()
    await audit_event("password_reset_requested", request=request, username=user.username, user_id=user.id)
    reset_url = build_action_url(request, "/reset-password", raw_token)
    await auth_pkg.send_password_reset_email(user.email, reset_url)


@router.post("/forgot-password", response_model=StatusMessageResponse)
async def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    background_tasks: BackgroundTasks,
):
    email = payload.email.strip().lower()
    limit_account_email(request, f"reset:{get_client_ip(request)}:{email}", "reset")
    background_tasks.add_task(_send_reset_if_account_exists, request, email)

    return {
        "status": "ok",
        "message": "If an account matches that email, a password reset link has been sent.",
    }


@router.post("/reset-password", response_model=SuccessMessageResponse)
async def reset_password(
    payload: ResetPasswordRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    raw_token = (payload.token or "").strip()
    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired password reset link.",
        )
    if len(payload.new_password) < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be at least 8 characters long.",
        )

    token_hash = hash_verification_token(raw_token)
    user = await auth_db.get_user_by_reset_token_hash(db, token_hash)
    if not user or not user.is_active:
        await audit_event("password_reset_failed", request=request, detail=audit_detail(reason="invalid_token"))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired password reset link.",
        )

    expires_at = user.reset_expires_at
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)

    if expires_at is None or expires_at < utcnow():
        user.reset_token_hash = None
        user.reset_expires_at = None
        await db.commit()
        await audit_event(
            "password_reset_failed",
            request=request,
            username=user.username,
            user_id=user.id,
            detail=audit_detail(reason="expired"),
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password reset link has expired. Please request a new one.",
        )

    next_version = int(getattr(user, "token_version", 1) or 1) + 1
    user.password_hash = hash_secret(payload.new_password)
    user.token_version = next_version
    user.reset_token_hash = None
    user.reset_expires_at = None
    await db.commit()

    set_user_token_version(user.username, next_version)
    await audit_event("password_reset", request=request, username=user.username, user_id=user.id)
    clear_session_cookie(response)
    return {
        "success": True,
        "message": "Password reset successfully. Please sign in with your new password.",
    }
