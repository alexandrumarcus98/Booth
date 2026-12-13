"""Vault-locked snapshot builder for GET /api/ops/v1/snapshot."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any, Literal

from sqlalchemy import func, select

from backend.app.database import AsyncSessionLocal
from backend.app.models import User, UserPasskey
from backend.app.schemas import (
    OpsMaintenanceItem,
    OpsMaintenanceSummary,
    OpsQueueItem,
    OpsQueueState,
    OpsServiceStatus,
    OpsSnapshotResponse,
    OpsTransferInfo,
    OpsUserSummary,
)
from backend.app.services.qbittorrent import qb_client
from backend.app.services.telemetry import get_live_telemetry
from backend.app.services.vault_rules import is_adult_release_name, is_adult_torrent
from backend.app.services.watchdog import collect_maintenance_status

MAX_OPS_QUEUE_ITEMS = 100
MAX_OPS_MAINTENANCE_ITEMS = 20

_ALLOWED_MAINTENANCE_SERVICES = frozenset({"radarr", "sonarr"})
_ACTIVE_RAW_STATES = frozenset({"downloading", "forceddl", "uploading", "forcedup", "metadl"})

_QB_STATE_MAP: dict[str, OpsQueueState] = {
    "downloading": "downloading",
    "forceddl": "downloading",
    "metadl": "downloading",
    "forcedmetadl": "downloading",
    "allocating": "downloading",
    "checkingdl": "downloading",
    "checkingresumedata": "downloading",
    "moving": "downloading",
    "uploading": "seeding",
    "forcedup": "seeding",
    "stalledup": "seeding",
    "checkingup": "seeding",
    "seeding": "seeding",
    "pausedup": "completed",
    "stoppedup": "completed",
    "completed": "completed",
    "pauseddl": "paused",
    "stoppeddl": "paused",
    "paused": "paused",
    "stopped": "paused",
    "stalleddl": "stalled",
    "stalled": "stalled",
    "queueddl": "queued",
    "queuedup": "queued",
    "queued": "queued",
    "error": "error",
    "missingfiles": "error",
}


def mask_email(email: str | None) -> str:
    """Mask an email as ``a***@e***.com`` without exposing the local part or domain."""
    raw = (email or "").strip()
    if not raw:
        return ""
    if "@" not in raw:
        return f"{raw[0]}***"
    local, domain = raw.rsplit("@", 1)
    local_masked = f"{local[0]}***" if local else "***"
    if "." in domain:
        host, tld = domain.rsplit(".", 1)
        domain_masked = f"{host[0]}***.{tld}" if host else f"***.{tld}"
    else:
        domain_masked = f"{domain[0]}***" if domain else "***"
    return f"{local_masked}@{domain_masked}"


def map_qb_state(raw_state: str | None, progress: float = 0.0) -> OpsQueueState:
    """Map a qBittorrent v4/v5 torrent state to the Ops contract QueueItem.state enum."""
    key = (raw_state or "").strip().lower()
    mapped = _QB_STATE_MAP.get(key)
    if mapped is not None:
        return mapped
    return "completed" if progress >= 1.0 else "paused"


def _is_adult_torrent_strict(torrent: Mapping[str, Any]) -> bool:
    cat = str(torrent.get("category") or "").lower()
    return "adult" in cat or is_adult_torrent(torrent)


def _is_active_torrent(torrent: Mapping[str, Any]) -> bool:
    if int(torrent.get("dlspeed") or 0) > 0 or int(torrent.get("upspeed") or 0) > 0:
        return True
    return str(torrent.get("state") or "").strip().lower() in _ACTIVE_RAW_STATES


async def _fetch_ops_users() -> list[OpsUserSummary]:
    async with AsyncSessionLocal() as db:
        stmt = (
            select(
                User.username,
                User.role,
                User.email,
                User.is_active,
                func.count(UserPasskey.id).label("passkey_count"),
            )
            .outerjoin(UserPasskey, UserPasskey.user_id == User.id)
            .group_by(User.id)
            .order_by(User.id.asc())
        )
        rows = (await db.execute(stmt)).all()

    users: list[OpsUserSummary] = []
    for username, role, email, is_active, passkey_count in rows:
        normalized_role: Literal["admin", "user"] = "admin" if str(role or "").lower() == "admin" else "user"
        users.append(
            OpsUserSummary(
                username=str(username or ""),
                role=normalized_role,
                email_masked=mask_email(str(email or "")),
                passkeys=int(passkey_count or 0),
                active=bool(is_active),
            )
        )
    return users


def _build_maintenance_summary(report: Mapping[str, Any]) -> OpsMaintenanceSummary:
    raw_stalled = report.get("stalled_torrents")
    stalled = [
        item
        for item in (raw_stalled if isinstance(raw_stalled, list) else [])
        if isinstance(item, Mapping) and not _is_adult_torrent_strict(item)
    ]

    raw_warnings = report.get("arr_warnings")
    arr_warnings: list[Mapping[str, Any]] = []
    for item in raw_warnings if isinstance(raw_warnings, list) else []:
        if not isinstance(item, Mapping):
            continue
        svc = str(item.get("service") or "").strip().lower()
        if svc not in _ALLOWED_MAINTENANCE_SERVICES:
            continue
        title = str(item.get("title") or "")
        if is_adult_release_name(title):
            continue
        arr_warnings.append(item)

    raw_duplicates = report.get("duplicates")
    duplicates: list[Mapping[str, Any]] = []
    for grp in raw_duplicates if isinstance(raw_duplicates, list) else []:
        if not isinstance(grp, Mapping):
            continue
        if is_adult_release_name(str(grp.get("normalized_title") or "")):
            continue
        grp_items = grp.get("items")
        if isinstance(grp_items, list) and any(
            isinstance(it, Mapping) and str(it.get("service") or "").strip().lower() == "whisparr" for it in grp_items
        ):
            continue
        duplicates.append(grp)

    items: list[OpsMaintenanceItem] = []
    for warn in arr_warnings[:MAX_OPS_MAINTENANCE_ITEMS]:
        svc = str(warn.get("service") or "").strip().lower()
        queue_id = int(warn.get("queue_id") or 0)
        raw_msgs = warn.get("messages")
        msgs = [str(m).strip() for m in (raw_msgs if isinstance(raw_msgs, list) else []) if m]
        message = "; ".join(msgs)[:256] if msgs else f"{svc.title()} download warning"
        items.append(
            OpsMaintenanceItem(
                id=f"{svc}:{queue_id}",
                title=str(warn.get("title") or "Unknown Queue Item")[:256],
                source=svc,
                message=message,
            )
        )

    return OpsMaintenanceSummary(
        stalled=len(stalled),
        arr_warnings=len(arr_warnings),
        duplicates=len(duplicates),
        items=items,
    )


async def build_ops_snapshot() -> OpsSnapshotResponse:
    """Build a vault-locked, infra-redacted ops snapshot from existing booth services."""
    telemetry, raw_torrents, maint_report, users = await asyncio.gather(
        get_live_telemetry(vault_unlocked=False, include_infra=False),
        qb_client.get_queue(filter_status="all"),
        collect_maintenance_status(vault_unlocked=False),
        _fetch_ops_users(),
    )

    services = [
        OpsServiceStatus(
            name=svc.name,
            connected=svc.connected,
            latency_ms=svc.latency_ms,
            version=svc.version,
        )
        for svc in telemetry.services
        if svc.name.strip().lower() != "whisparr"
    ]

    visible_torrents = [t for t in raw_torrents if not _is_adult_torrent_strict(t)]
    down_bps = sum(max(0, int(t.get("dlspeed") or 0)) for t in visible_torrents)
    up_bps = sum(max(0, int(t.get("upspeed") or 0)) for t in visible_torrents)
    active_torrents = sum(1 for t in visible_torrents if _is_active_torrent(t))

    queue_items: list[OpsQueueItem] = []
    for t in visible_torrents[:MAX_OPS_QUEUE_ITEMS]:
        progress = max(0.0, min(1.0, float(t.get("progress") or 0.0)))
        queue_items.append(
            OpsQueueItem(
                hash=str(t.get("hash") or ""),
                name=str(t.get("name") or "Unknown"),
                category=str(t.get("category") or ""),
                state=map_qb_state(str(t.get("state") or ""), progress=progress),
                progress=round(progress, 4),
                size=max(0, int(t.get("size") or 0)),
                dlspeed=max(0, int(t.get("dlspeed") or 0)),
                upspeed=max(0, int(t.get("upspeed") or 0)),
                ratio=round(max(0.0, float(t.get("ratio") or 0.0)), 4),
                eta=int(t.get("eta") if t.get("eta") is not None else 8640000),
                num_seeds=max(0, int(t.get("num_seeds") or 0)),
                num_leechs=max(0, int(t.get("num_leechs") or 0)),
            )
        )

    free_disk_bytes = max(
        0,
        int(telemetry.free_disk_space_bytes or maint_report.get("disk_free_bytes") or 0),
    )

    return OpsSnapshotResponse(
        services=services,
        transfer=OpsTransferInfo(down_bps=down_bps, up_bps=up_bps),
        free_disk_bytes=free_disk_bytes,
        active_torrents=active_torrents,
        queue=queue_items,
        maintenance=_build_maintenance_summary(maint_report),
        users=users,
        loops=telemetry.background_loops,
    )
