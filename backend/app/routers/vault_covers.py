"""Adult Vault (/api/vault/x/cover/*) cover art proxy routes."""

from __future__ import annotations

import re

from fastapi import Depends, HTTPException, Response, status

from backend.app.routers._access import vault_router
from backend.app.security import require_vault_unlocked
from backend.app.services.arr_client import whisparr_client

router = vault_router(prefix="/api/vault/x/cover", tags=["Adult Vault Covers"])

_WHISPARR_ID_RE = re.compile(r"^whisparr:([1-9]\d{0,9})$")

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
    """Proxy Whisparr local MediaCover artwork inside the unlocked Adult Vault only."""
    match = _WHISPARR_ID_RE.match(item_id.strip())
    if not match:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")

    external_id = int(match.group(1))
    result = await whisparr_client.fetch_whisparr_cover(external_id)
    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")

    data, mime = result
    return Response(content=data, media_type=mime, headers=_COVER_HEADERS)
