"""User registration and email verification endpoints."""

from __future__ import annotations

import hmac
import re

from fastapi import BackgroundTasks, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import settings
from backend.app.database import AsyncSessionLocal, get_db
from backend.app.models import User, utcnow
from backend.app.routers.auth._shared import (
    build_verify_url,
    issue_session_cookie,
    limit_account_email,
    router,
    set_verification_token,
    verify_router,
    verify_user_by_token,
)
from backend.app.schemas import (
    LoginResponse,
    RegisterRequest,
    ResendVerificationRequest,
    StatusMessageResponse,
    VerificationSentResponse,
    VerifyEmailRequest,
)
from backend.app.security import (
    get_client_ip,
    hash_secret,
    register_limiter,
)
from backend.app.services import auth_db
from backend.app.services.audit import audit_detail, audit_event


@router.post("/register", response_model=LoginResponse | VerificationSentResponse)
async def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    if not settings.ALLOW_REGISTRATION:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Public registration is disabled on this node.",
        )

    ip = get_client_ip(request)
    is_limited, retry_after = register_limiter.is_rate_limited(ip)
    if is_limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many registration attempts. Please wait {retry_after} seconds.",
        )

    expected_invite = (settings.REGISTRATION_INVITE_CODE or "").strip()
    if expected_invite:
        provided_invite = (payload.invite_code or "").strip()
        if not provided_invite or not hmac.compare_digest(provided_invite, expected_invite):
            register_limiter.record_failure(ip)
            await audit_event("register_failed", request=request, detail=audit_detail(reason="bad_invite"))
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Invalid or missing registration invite code.",
            )

    uname = payload.username.strip()
    if len(uname) < 3 or not re.match(r"^[a-zA-Z0-9_-]+$", uname):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Username must be at least 3 characters and contain only letters, numbers, hyphens, and underscores."
            ),
        )

    email = payload.email.strip().lower()
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid email address format.",
        )

    allowed_emails = settings.get_allowed_emails_set()
    if allowed_emails and email not in allowed_emails:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Registration is restricted to approved email addresses.",
        )

    if len(payload.password) < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be at least 8 characters long.",
        )

    existing = await auth_db.get_user_by_username_ci_or_email(db, uname.lower(), email)
    if existing:
        detail = (
            "Username is already registered."
            if existing.username.lower() == uname.lower()
            else "Email is already registered."
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)

    user_count = await auth_db.count_users(db)
    role = "admin" if user_count == 0 else "user"

    pw_hash = hash_secret(payload.password)
    require_verify = bool(settings.REQUIRE_EMAIL_VERIFICATION)

    new_user = User(
        username=uname,
        email=email,
        password_hash=pw_hash,
        role=role,
        is_active=True,
        vault_pin_hash="",
        email_verified_at=None if require_verify else utcnow(),
    )

    raw_token = set_verification_token(new_user) if require_verify else None
    try:
        new_user = await auth_db.commit_and_refresh_user(db, new_user)
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username or email is already registered.",
        ) from exc

    await audit_event(
        "register",
        request=request,
        username=new_user.username,
        user_id=new_user.id,
        detail=audit_detail(role=new_user.role, verify_required=require_verify),
    )

    if require_verify and raw_token is not None:
        from backend.app.routers import auth as auth_pkg

        verify_url = build_verify_url(request, raw_token)
        await auth_pkg.send_verification_email(new_user.email, verify_url)
        return VerificationSentResponse(
            status="verification_sent",
            email=new_user.email,
            message="Verification email sent. Please check your inbox to activate your account.",
        )

    issue_session_cookie(response, new_user)
    return LoginResponse(
        success=True,
        username=new_user.username,
        email=new_user.email,
        role=new_user.role,
        vault_unlocked=False,
        message=f"Account created successfully with role '{new_user.role}'",
    )


@verify_router.get("/verify-email")
async def verify_email_redirect(
    request: Request,
    token: str = Query(""),
    db: AsyncSession = Depends(get_db),
):
    try:
        user = await verify_user_by_token(token, db)
    except HTTPException:
        return RedirectResponse(url="/login?verify_error=1", status_code=status.HTTP_302_FOUND)

    await audit_event("email_verified", request=request, username=user.username, user_id=user.id)

    redirect = RedirectResponse(url="/login?verified=1", status_code=status.HTTP_302_FOUND)
    issue_session_cookie(redirect, user)
    return redirect


@router.post("/verify-email", response_model=LoginResponse)
async def verify_email_api(
    payload: VerifyEmailRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    user = await verify_user_by_token(payload.token, db)
    await audit_event("email_verified", request=request, username=user.username, user_id=user.id)
    issue_session_cookie(response, user)
    return LoginResponse(
        success=True,
        username=user.username,
        email=user.email,
        role=user.role or "user",
        vault_unlocked=False,
        message="Email verified successfully.",
    )


async def _send_verification_if_unverified(request: Request, email: str) -> None:
    """Runs after the response, so its timing doesn't depend on whether the account exists."""
    from backend.app.routers import auth as auth_pkg

    async with AsyncSessionLocal() as db:
        user = await auth_db.get_user_by_email(db, email)
        if not user or not user.is_active or user.email_verified_at is not None:
            return
        raw_token = set_verification_token(user)
        await db.commit()
    await auth_pkg.send_verification_email(user.email, build_verify_url(request, raw_token))


@router.post("/resend-verification", response_model=StatusMessageResponse)
async def resend_verification(
    payload: ResendVerificationRequest,
    request: Request,
    background_tasks: BackgroundTasks,
):
    email = payload.email.strip().lower()
    limit_account_email(request, f"{get_client_ip(request)}:{email}", "verification")
    background_tasks.add_task(_send_verification_if_unverified, request, email)

    return {
        "status": "ok",
        "message": "If an unverified account matches that email, a verification link has been sent.",
    }
