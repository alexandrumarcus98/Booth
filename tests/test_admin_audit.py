"""GET /api/admin/audit: admin-only, paginated, Vault-aware."""

from __future__ import annotations

import time
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from backend.app.config import settings
from backend.app.database import AsyncSessionLocal, init_db
from backend.app.main import app
from backend.app.models import User
from backend.app.security import create_session_token
from backend.app.services.audit import audit_event


@pytest.fixture(autouse=True)
async def _db_ready():
    await init_db()


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _admin_headers(*, vault_unlocked: bool = False) -> dict[str, str]:
    async with AsyncSessionLocal() as db:
        admin = (await db.execute(select(User).where(User.username == settings.ADMIN_USERNAME))).scalars().first()
        assert admin is not None
        ver = int(admin.token_version or 1)
    token = create_session_token(
        settings.ADMIN_USERNAME,
        role="admin",
        vault_unlocked=vault_unlocked,
        vault_exp=int(time.time()) + 600 if vault_unlocked else None,
        ver=ver,
    )
    return {"Cookie": f"{settings.COOKIE_NAME}={token}"}


async def _seed(username: str, count: int, *, adult_every: int = 0, event: str = "seeded") -> None:
    for i in range(count):
        is_adult = bool(adult_every) and i % adult_every == 0
        await audit_event(event, username=username, detail=f"i={i}", is_adult=is_adult)


async def _pages(client: AsyncClient, headers: dict[str, str], **params) -> list[list[dict]]:
    pages: list[list[dict]] = []
    before_id = None
    while True:
        query = dict(params)
        if before_id is not None:
            query["before_id"] = before_id
        r = await client.get("/api/admin/audit", params=query, headers=headers)
        assert r.status_code == 200, r.text
        body = r.json()
        pages.append(body["items"])
        before_id = body["next_before_id"]
        if before_id is None:
            return pages
        assert len(pages) < 50, "pagination did not terminate"


@pytest.mark.asyncio
async def test_admin_audit_requires_admin():
    user_tok = create_session_token(f"nobody_{uuid.uuid4().hex[:6]}", role="user", ver=1)
    async with _client() as client:
        anon = await client.get("/api/admin/audit")
        as_user = await client.get("/api/admin/audit", headers={"Cookie": f"{settings.COOKIE_NAME}={user_tok}"})
    assert anon.status_code == 401
    assert as_user.status_code in (401, 403)


@pytest.mark.asyncio
async def test_admin_audit_paginates():
    name = f"pg_{uuid.uuid4().hex[:8]}"
    await _seed(name, 120)
    async with _client() as client:
        pages = await _pages(client, await _admin_headers(), username=name, limit=50)
    assert [len(p) for p in pages] == [50, 50, 20]
    ids = [item["id"] for page in pages for item in page]
    assert ids == sorted(ids, reverse=True)
    assert len(set(ids)) == 120
    first = pages[0][0]
    assert set(first) == {"id", "created_at", "event", "username", "ip_address", "detail"}
    assert first["detail"] == "i=119"


@pytest.mark.asyncio
async def test_admin_audit_limit_bounds():
    async with _client() as client:
        headers = await _admin_headers()
        too_big = await client.get("/api/admin/audit", params={"limit": 201}, headers=headers)
        zero = await client.get("/api/admin/audit", params={"limit": 0}, headers=headers)
    assert too_big.status_code == 422
    assert zero.status_code == 422


@pytest.mark.asyncio
async def test_admin_audit_filters_event_and_username():
    name = f"flt_{uuid.uuid4().hex[:8]}"
    other = f"flt_{uuid.uuid4().hex[:8]}"
    await _seed(name, 3, event="filter_a")
    await _seed(name, 2, event="filter_b")
    await _seed(other, 4, event="filter_a")
    async with _client() as client:
        headers = await _admin_headers()
        r = await client.get("/api/admin/audit", params={"username": name, "event": "filter_a"}, headers=headers)
    items = r.json()["items"]
    assert len(items) == 3
    assert {i["event"] for i in items} == {"filter_a"}
    assert {i["username"] for i in items} == {name}


@pytest.mark.asyncio
async def test_admin_audit_hides_adult_rows_when_locked():
    name = f"vlt_{uuid.uuid4().hex[:8]}"
    await _seed(name, 10, adult_every=2)  # i = 0,2,4,6,8 are adult
    async with _client() as client:
        locked_pages = await _pages(client, await _admin_headers(), username=name, limit=3)
        unlocked_pages = await _pages(client, await _admin_headers(vault_unlocked=True), username=name, limit=3)
    locked = [item for page in locked_pages for item in page]
    assert [len(p) for p in locked_pages] == [3, 2]
    assert sorted(item["detail"] for item in locked) == ["i=1", "i=3", "i=5", "i=7", "i=9"]
    unlocked = [item for page in unlocked_pages for item in page]
    assert len(unlocked) == 10
