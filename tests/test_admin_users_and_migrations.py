import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from backend.app.config import settings
from backend.app.database import _ALEMBIC_INI_PATH, AsyncSessionLocal, _apply_alembic_migrations, engine, init_db
from backend.app.main import app
from backend.app.models import Base, User
from backend.app.security import create_session_token, hash_secret


def _head_revision() -> str:
    head = ScriptDirectory.from_config(Config(str(_ALEMBIC_INI_PATH))).get_current_head()
    assert head is not None
    return head


@pytest.mark.asyncio
async def test_alembic_migrations_set_version_on_init_db():
    await init_db()
    async with engine.connect() as conn:
        ver = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar()
        assert ver == _head_revision()


@pytest.mark.asyncio
async def test_alembic_upgrade_on_empty_database(tmp_path):
    db_path = tmp_path / "empty.db"
    test_engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    try:
        async with test_engine.begin() as conn:
            await conn.run_sync(_apply_alembic_migrations)

        async with test_engine.connect() as conn:
            ver = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar()
            assert ver == _head_revision()

            tables = {
                row[0]
                for row in (await conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))).fetchall()
            }
            assert {
                "users",
                "user_passkeys",
                "audit_logs",
                "grab_history",
                "search_logs",
                "encrypted_settings",
                "playback_progress",
                "library_items",
                "library_items_fts",
                "release_cache",
                "release_cache_fts",
            }.issubset(tables)

            audit_cols = {row[1] for row in (await conn.execute(text("PRAGMA table_info(audit_logs)"))).fetchall()}
            assert "is_adult" in audit_cols
            audit_indexes = {row[1] for row in (await conn.execute(text("PRAGMA index_list(audit_logs)"))).fetchall()}
            assert "ix_audit_logs_created_at" in audit_indexes

            # Verify FTS5 virtual table works on fresh Alembic-migrated DB
            await conn.execute(
                text(
                    "INSERT INTO library_items (service, external_id, title, clean_title, updated_at) "
                    "VALUES ('radarr', 1, 'Dune Part Two', 'duneparttwo', 1.0)"
                )
            )
            await conn.execute(text("INSERT INTO library_items_fts(library_items_fts) VALUES('rebuild')"))
            hits = (
                await conn.execute(text("SELECT title FROM library_items_fts WHERE library_items_fts MATCH 'dune'"))
            ).fetchall()
            assert len(hits) == 1
    finally:
        await test_engine.dispose()


@pytest.mark.asyncio
async def test_alembic_stamps_and_upgrades_legacy_database(tmp_path):
    db_path = tmp_path / "legacy.db"
    test_engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    try:
        # Build DB via the legacy pre-Alembic path (create_all + raw FTS5, no alembic_version)
        async with test_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            # Columns/tables added by post-baseline migrations did not exist in pre-Alembic databases.
            await conn.execute(text("ALTER TABLE audit_logs DROP COLUMN is_adult"))
            await conn.execute(text("DROP TABLE IF EXISTS release_cache"))
            await conn.execute(
                text("CREATE INDEX IF NOT EXISTS ix_grab_history_created_at ON grab_history (created_at DESC)")
            )
            await conn.execute(
                text("CREATE INDEX IF NOT EXISTS ix_search_logs_created_at ON search_logs (created_at DESC)")
            )
            await conn.execute(
                text("CREATE INDEX IF NOT EXISTS ix_audit_logs_created_at ON audit_logs (created_at DESC)")
            )
            await conn.execute(
                text(
                    """
                    CREATE TABLE IF NOT EXISTS library_items (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        service TEXT NOT NULL,
                        external_id INTEGER NOT NULL,
                        title TEXT NOT NULL,
                        clean_title TEXT NOT NULL,
                        year INTEGER DEFAULT 0,
                        has_file INTEGER DEFAULT 0,
                        monitored INTEGER DEFAULT 1,
                        file_path TEXT DEFAULT '',
                        size_bytes BIGINT DEFAULT 0,
                        updated_at REAL NOT NULL,
                        UNIQUE(service, external_id)
                    )
                    """
                )
            )
            await conn.execute(
                text(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS library_items_fts USING fts5(
                        title,
                        clean_title,
                        service UNINDEXED,
                        year UNINDEXED,
                        has_file UNINDEXED,
                        external_id UNINDEXED,
                        content='library_items',
                        content_rowid='id',
                        tokenize='unicode61 remove_diacritics 2'
                    )
                    """
                )
            )
            await conn.execute(
                text(
                    "INSERT INTO users (username, email, password_hash, role, is_active, token_version, created_at) "
                    "VALUES ('legacy_user', 'legacy@example.com', 'hash', 'user', 1, 1, CURRENT_TIMESTAMP)"
                )
            )

        # Running startup migration must stamp baseline without dropping existing rows
        async with test_engine.begin() as conn:
            await conn.run_sync(_apply_alembic_migrations)

        async with test_engine.connect() as conn:
            ver = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar()
            assert ver == _head_revision()
            uname = (await conn.execute(text("SELECT username FROM users WHERE username = 'legacy_user'"))).scalar()
            assert uname == "legacy_user"
    finally:
        await test_engine.dispose()


@pytest.mark.asyncio
async def test_admin_users_list_and_role_update():
    await init_db()
    async with AsyncSessionLocal() as db:
        admin = (await db.execute(select(User).where(User.username == settings.ADMIN_USERNAME))).scalars().first()
        assert admin is not None

        std = (await db.execute(select(User).where(User.username == "alice_admin_test"))).scalars().first()
        if not std:
            std = User(
                username="alice_admin_test",
                email="alice_admin_test@example.com",
                password_hash=hash_secret("pass1234"),
                role="user",
                is_active=True,
                token_version=1,
            )
            db.add(std)
            await db.commit()
            await db.refresh(std)
        std_id = int(std.id)

    admin_tok = create_session_token(settings.ADMIN_USERNAME, role="admin", ver=int(admin.token_version or 1))
    user_tok = create_session_token("alice_admin_test", role="user", ver=1)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Non-admin must be rejected
        r_forbid = await client.get("/api/admin/users", headers={"Cookie": f"{settings.COOKIE_NAME}={user_tok}"})
        assert r_forbid.status_code == 403

        # Admin lists users
        r_list = await client.get(
            "/api/admin/users",
            headers={"Cookie": f"{settings.COOKIE_NAME}={admin_tok}"},
        )
        assert r_list.status_code == 200
        users = r_list.json()["users"]
        assert any(u["username"] == "alice_admin_test" for u in users)

        # Admin promotes & revokes sessions
        r_patch = await client.patch(
            f"/api/admin/users/{std_id}",
            json={"role": "admin", "revoke_sessions": True},
            headers={"Cookie": f"{settings.COOKIE_NAME}={admin_tok}"},
        )
        assert r_patch.status_code == 200
        updated = r_patch.json()
        assert updated["role"] == "admin"
        assert updated["token_version"] >= 2

        # Cannot demote self
        r_self = await client.patch(
            f"/api/admin/users/{int(admin.id)}",
            json={"role": "user"},
            headers={"Cookie": f"{settings.COOKIE_NAME}={admin_tok}"},
        )
        assert r_self.status_code == 400


@pytest.mark.asyncio
async def test_is_adult_migration_flags_existing_vault_rows(tmp_path):
    """Rows written before the is_adult column existed must not leak Vault activity while locked."""
    from alembic import command

    db_path = tmp_path / "pre_is_adult.db"
    test_engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")

    def _upgrade(sync_conn, revision: str) -> None:
        cfg = Config(str(_ALEMBIC_INI_PATH))
        cfg.attributes["connection"] = sync_conn
        cfg.attributes["configure_logger"] = False
        command.upgrade(cfg, revision)

    try:
        async with test_engine.begin() as conn:
            await conn.run_sync(_upgrade, "70687e894ef0")
            await conn.execute(
                text(
                    "INSERT INTO audit_logs (username, event, detail, created_at) VALUES "
                    "('a', 'vault_unlock_passkey', 'Unlocked Adult Vault via passkey ''Phone''', CURRENT_TIMESTAMP), "
                    "('a', 'passkey_login', 'Signed in with passkey', CURRENT_TIMESTAMP)"
                )
            )
        async with test_engine.begin() as conn:
            await conn.run_sync(_upgrade, "head")
        async with test_engine.connect() as conn:
            flags = dict((await conn.execute(text("SELECT event, is_adult FROM audit_logs"))).fetchall())
        assert flags == {"vault_unlock_passkey": 1, "passkey_login": 0}
    finally:
        await test_engine.dispose()
