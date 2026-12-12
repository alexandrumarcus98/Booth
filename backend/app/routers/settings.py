from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import settings
from backend.app.database import get_db
from backend.app.observability import init_sentry
from backend.app.routers._access import admin_router
from backend.app.schemas import (
    SettingsResponse,
    SettingsUpdateRequest,
    SettingsUpdateResponse,
)
from backend.app.security import hash_secret, require_admin
from backend.app.services.audit import audit_detail, audit_event
from backend.app.services.auth_db import (
    delete_encrypted_setting,
    get_user_by_username,
    list_encrypted_setting_keys,
    save_encrypted_setting,
)
from backend.app.services.prowlarr import prowlarr_client
from backend.app.services.qbittorrent import qb_client

router = admin_router(prefix="/api/settings", tags=["Settings & Credentials"])

_VAULT_SETTING_KEYS = frozenset({"vault_pin", "whisparr_api_key"})


@router.get("", response_model=SettingsResponse)
async def get_settings_status(
    session: dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    overrides = await list_encrypted_setting_keys(db)

    return SettingsResponse(
        ai_provider=settings.AI_PROVIDER,
        gemini_api_key_configured=bool(settings.GEMINI_API_KEY) or overrides.get("gemini_api_key", False),
        gemini_model=settings.GEMINI_MODEL,
        github_token_configured=bool(settings.GITHUB_TOKEN) or overrides.get("github_token", False),
        github_model=settings.GITHUB_MODEL,
        seedbox_host=settings.SEEDBOX_HOST,
        seedbox_user=settings.SEEDBOX_USER,
        qbittorrent_configured=bool(settings.QBITTORRENT_URL),
        prowlarr_configured=bool(settings.PROWLARR_API_KEY) or overrides.get("prowlarr_api_key", False),
        radarr_configured=bool(settings.RADARR_API_KEY) or overrides.get("radarr_api_key", False),
        sonarr_configured=bool(settings.SONARR_API_KEY) or overrides.get("sonarr_api_key", False),
        whisparr_configured=bool(settings.WHISPARR_API_KEY) or overrides.get("whisparr_api_key", False),
        cross_seed_configured=bool(settings.CROSS_SEED_URL),
        vault_pin_configured=True,
        sentry_configured=bool(settings.SENTRY_DSN) or overrides.get("sentry_dsn", False),
    )


@router.post("", response_model=SettingsUpdateResponse)
async def update_settings(
    payload: SettingsUpdateRequest,
    request: Request,
    session: dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    updated = []

    async def save_override(key: str, val: str):
        await save_encrypted_setting(db, key, val)
        updated.append(key)

    if payload.gemini_api_key:
        await save_override("gemini_api_key", payload.gemini_api_key)
        settings.GEMINI_API_KEY = payload.gemini_api_key

    if payload.github_token:
        await save_override("github_token", payload.github_token)
        settings.GITHUB_TOKEN = payload.github_token

    if payload.ai_provider:
        await save_override("ai_provider", payload.ai_provider)
        settings.AI_PROVIDER = payload.ai_provider

    if payload.prowlarr_api_key:
        await save_override("prowlarr_api_key", payload.prowlarr_api_key)
        settings.PROWLARR_API_KEY = payload.prowlarr_api_key
        prowlarr_client._indexer_cache = None

    if payload.radarr_api_key:
        await save_override("radarr_api_key", payload.radarr_api_key)
        settings.RADARR_API_KEY = payload.radarr_api_key

    if payload.sonarr_api_key:
        await save_override("sonarr_api_key", payload.sonarr_api_key)
        settings.SONARR_API_KEY = payload.sonarr_api_key

    if payload.whisparr_api_key:
        await save_override("whisparr_api_key", payload.whisparr_api_key)
        settings.WHISPARR_API_KEY = payload.whisparr_api_key

    if payload.cross_seed_api_key:
        await save_override("cross_seed_api_key", payload.cross_seed_api_key)
        settings.CROSS_SEED_API_KEY = payload.cross_seed_api_key

    if payload.qbittorrent_password:
        await save_override("qbittorrent_password", payload.qbittorrent_password)
        settings.QBITTORRENT_PASSWORD = payload.qbittorrent_password
        qb_client._cookie = None

    if payload.vault_pin and payload.vault_pin.strip():
        clean_pin = payload.vault_pin.strip()
        await save_override("vault_pin", clean_pin)
        username = session.get("sub", settings.ADMIN_USERNAME)
        user = await get_user_by_username(db, username)
        if user:
            user.vault_pin_hash = hash_secret(clean_pin)
        settings.VAULT_PIN = clean_pin

    if payload.sentry_dsn is not None:
        cleaned_dsn = payload.sentry_dsn.strip()
        if cleaned_dsn:
            await save_override("sentry_dsn", cleaned_dsn)
            settings.SENTRY_DSN = cleaned_dsn
            init_sentry(cleaned_dsn)
        else:
            await delete_encrypted_setting(db, "sentry_dsn")
            settings.SENTRY_DSN = ""
            updated.append("sentry_dsn")

    await db.commit()
    if updated:
        # Key names only: values are secrets.
        await audit_event(
            "settings_updated",
            request=request,
            username=session.get("sub") or None,
            detail=audit_detail(keys=",".join(updated)),
            # Vault-related key names stay hidden from locked sessions.
            is_adult=any(key in _VAULT_SETTING_KEYS for key in updated),
        )
    return {"success": True, "updated": updated}
