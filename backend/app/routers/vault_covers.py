"""Adult Vault (/api/vault/x/cover/*) saved cover images."""

from __future__ import annotations

import asyncio
import re

from fastapi import Depends, HTTPException, Response, status

from backend.app.routers._access import vault_router
from backend.app.security import require_vault_unlocked
from backend.app.services.vault_covers import read_cover

router = vault_router(prefix="/api/vault/x/cover", tags=["Adult Vault Covers"])

_COVER_ID_RE = re.compile(r"qb:([0-9a-f]{40})")

_COVER_HEADERS = {
    "Cache-Control": "no-store, private",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Disposition": "inline",
}


@router.get("/{item_id}")
async def get_vault_cover(
    item_id: str,
    _session: dict = Depends(require_vault_unlocked),
):
    """Serve a saved cover inside the unlocked Adult Vault only. Never creates one."""
    match = _COVER_ID_RE.fullmatch(item_id)
    data = await asyncio.to_thread(read_cover, match.group(1)) if match else None
    if data is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
    return Response(content=data, media_type="image/jpeg", headers=_COVER_HEADERS)
