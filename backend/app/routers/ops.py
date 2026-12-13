"""Machine-to-machine loopback Ops API (/api/ops/v1/*) for the local ops-agent."""

from __future__ import annotations

from typing import Any

from fastapi import Depends, HTTPException, Request, status

from backend.app.routers._access import public_router
from backend.app.schemas import (
    OpsBlacklistResearchRequest,
    OpsQueueActionRequest,
    OpsSnapshotResponse,
    QueueActionResponse,
)
from backend.app.services.arr_blacklist import (
    BlacklistResearchRequest,
    perform_blacklist_research,
)
from backend.app.services.ops_auth import require_ops_token
from backend.app.services.ops_snapshot import build_ops_snapshot
from backend.app.services.queue_actions import perform_queue_action

router = public_router(
    prefix="/api/ops/v1",
    tags=["Ops"],
    dependencies=[Depends(require_ops_token)],
    include_in_schema=False,
)

_OPS_ACTOR = "ops-agent"


def _parse_ops_blacklist_target(target: str) -> tuple[str, int]:
    raw = target.strip()
    service, sep, raw_id = raw.partition(":")
    svc = service.strip().lower()
    if svc == "whisparr":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
    if not sep or svc not in {"radarr", "sonarr"} or not raw_id.isdigit() or len(raw_id) > 10:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid target; expected radarr:<id> or sonarr:<id>.",
        )
    queue_id = int(raw_id)
    if queue_id < 1:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid target; queue id must be >= 1.",
        )
    return svc, queue_id


@router.get("/snapshot", response_model=OpsSnapshotResponse)
async def ops_snapshot() -> OpsSnapshotResponse:
    """Return a vault-locked snapshot of services, queue, transfer, maintenance, users, and loops."""
    return await build_ops_snapshot()


@router.post("/queue/action", response_model=QueueActionResponse)
async def ops_queue_action(
    payload: OpsQueueActionRequest,
    request: Request,
) -> dict[str, Any]:
    """Forward a single-hash pause or resume action under vault-locked semantics."""
    return await perform_queue_action(
        action=payload.action,
        hashes=payload.hashes,
        delete_files=False,
        vault_unlocked=False,
        actor=_OPS_ACTOR,
        request=request,
    )


@router.post("/maintenance/blacklist-research")
async def ops_blacklist_research(
    payload: OpsBlacklistResearchRequest,
    request: Request,
) -> dict[str, Any]:
    """Forward a Radarr/Sonarr blacklist-and-research action under vault-locked semantics."""
    svc, queue_id = _parse_ops_blacklist_target(payload.target)
    req = BlacklistResearchRequest(
        service=svc,
        queue_id=queue_id,
        search_again=True,
    )
    return await perform_blacklist_research(
        payload=req,
        vault_unlocked=False,
        actor=_OPS_ACTOR,
        request=request,
    )
