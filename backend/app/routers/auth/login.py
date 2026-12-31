"""Login, logout, config, and current-session endpoints."""

from __future__ import annotations

from fastapi import Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import settings
from backend.app.database import get_db
from backend.app.routers.auth._shared import (
    _require_active_db_user,
    _user_router,
    clear_session_cookie,
    issue_session_cookie,
    router,
)
from backend.app.schemas import (
    AuthConfigResponse,
    AuthMeResponse,
    LoginRequest,
    LoginResponse,
    SuccessMessageResponse,
)
from backend.app.security import (
    check_vault_unlocked,
    decode_session_token,
    extract_session_token,
    get_client_ip,
    get_current_session,
    login_limiter,
    set_user_token_version,
    verify_login_secret,
)
from backend.app.services import auth_db
from backend.app.services.audit import audit_detail, audit_event, first_in_window


@router.get("/config", response_model=AuthConfigResponse)
async def get_auth_config():
    """Return public authentication capabilities for the login/register page."""
    return AuthConfigResponse(
        allow_registration=bool(settings.ALLOW_REGISTRATION),
        invite_required=bool((settings.REGISTRATION_INVITE_CODE or "").strip()),
        vault_timeout_minutes=int(settings.VAULT_TIMEOUT_MINUTES),
        require_email_verification=bool(settings.REQUIRE_EMAIL_VERIFICATION),
    )


@router.post("/login", response_model=LoginResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    ip = get_client_ip(request)
    is_limited, retry_after = login_limiter.is_rate_limited(ip)
    if is_limited:
        if first_in_window(f"login_rl:{ip}"):  # one row per IP per window, not one per flooded request
            await audit_event("login_failed", request=request, detail=audit_detail(reason="rate_limited"))
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many failed login attempts. Please wait {retry_after} seconds before trying again.",
        )

    login_ident = payload.username.strip().lower()
    user = await auth_db.get_user_by_username_ci_or_email(db, login_ident, login_ident)

    authenticated = False
    password_ok = verify_login_secret(payload.password, user.password_hash if user else None)
    if user and password_ok:
        if not user.is_active:
            await audit_event(
                "login_failed",
                request=request,
                username=user.username,
                user_id=user.id,
                detail=audit_detail(reason="suspended"),
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Account is suspended. Please contact the administrator.",
            )
        authenticated = True

    if not authenticated:
        login_limiter.record_failure(ip)
        # Only name the account when it exists: unknown identifiers are often mistyped passwords.
        await audit_event(
            "login_failed",
            request=request,
            username=user.username if user else None,
            user_id=user.id if user else None,
            detail=audit_detail(ident=None if user else "unknown", reason="bad_credentials"),
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username/email or password",
        )

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username/email or password",
        )

    if settings.REQUIRE_EMAIL_VERIFICATION and user.email_verified_at is None:
        login_limiter.reset(ip)
        await audit_event(
            "login_failed",
            request=request,
            username=user.username,
            user_id=user.id,
            detail=audit_detail(reason="unverified"),
        )
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={"detail": "Email not verified", "code": "EMAIL_UNVERIFIED"},
        )

    login_limiter.reset(ip)
    issue_session_cookie(response, user)
    await audit_event(
        "login_success",
        request=request,
        username=user.username,
        user_id=user.id,
        detail=audit_detail(method="password"),
    )

    return LoginResponse(
        success=True,
        username=user.username,
        email=user.email,
        role=user.role or "user",
        vault_unlocked=False,
        message="Login successful",
    )


@router.post("/logout", response_model=SuccessMessageResponse)
async def logout(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    token = extract_session_token(request)
    if token:
        payload = decode_session_token(token)
        username = (payload.get("sub") or "").strip() if payload else ""
        if username:
            user = await auth_db.get_user_by_username(db, username)
            if user:
                next_ver = int(getattr(user, "token_version", 1) or 1) + 1
                user.token_version = next_ver
                await db.commit()
                set_user_token_version(user.username, next_ver)
                await audit_event("logout", request=request, username=user.username, user_id=user.id)

    clear_session_cookie(response)
    return {"success": True, "message": "Logged out successfully"}


@_user_router.get("/me", response_model=AuthMeResponse)
async def get_me(
    session: dict = Depends(get_current_session),
    db: AsyncSession = Depends(get_db),
):
    await _require_active_db_user(session, db)
    vault_active = check_vault_unlocked(session)
    return {
        "authenticated": True,
        "username": session.get("sub", ""),
        "email": session.get("email", ""),
        "role": session.get("role", "user"),
        "vault_unlocked": vault_active,
    }
