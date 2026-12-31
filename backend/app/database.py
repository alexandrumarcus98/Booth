import logging
from collections.abc import AsyncGenerator
from pathlib import Path

from alembic.config import Config
from sqlalchemy import event as _sa_event
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from alembic import command
from backend.app.config import settings
from backend.app.models import User

logger = logging.getLogger(__name__)

BASELINE_REVISION = "70687e894ef0"
_ALEMBIC_INI_PATH = Path(__file__).resolve().parents[2] / "alembic.ini"

# Ensure data folder exists
data_path = Path(settings.DATA_DIR)
data_path.mkdir(parents=True, exist_ok=True)

engine = create_async_engine(
    settings.DATABASE_URL,
    echo=settings.DEBUG,
    future=True,
)


@_sa_event.listens_for(engine.sync_engine, "connect")
def _configure_sqlite_pragmas(dbapi_connection, connection_record) -> None:
    """Apply high-concurrency SQLite pragmas on every physical connection."""
    if "sqlite" not in settings.DATABASE_URL.lower():
        return
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON;")
    cursor.execute("PRAGMA journal_mode=WAL;")
    cursor.execute("PRAGMA synchronous=NORMAL;")
    cursor.execute("PRAGMA cache_size=-32000;")
    cursor.execute("PRAGMA temp_store=MEMORY;")
    cursor.execute("PRAGMA busy_timeout=5000;")
    cursor.close()


AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db() -> AsyncGenerator[AsyncSession]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


def _apply_alembic_migrations(sync_conn) -> None:
    """Stamp legacy databases on first run, then upgrade schema to Alembic head."""
    cfg = Config(str(_ALEMBIC_INI_PATH))
    cfg.attributes["connection"] = sync_conn
    cfg.attributes["configure_logger"] = False

    inspector = sa_inspect(sync_conn)
    has_alembic = inspector.has_table("alembic_version")
    has_existing_tables = inspector.has_table("users")
    if not has_alembic and has_existing_tables:
        command.stamp(cfg, BASELINE_REVISION)
    command.upgrade(cfg, "head")


async def init_db() -> None:
    # Import security helpers here to avoid circular dependencies
    from backend.app.security import hash_secret

    async with engine.begin() as conn:
        await conn.run_sync(_apply_alembic_migrations)

    # Ensure admin user has role and email
    async with AsyncSessionLocal() as session:
        stmt = select(User).where(User.username == settings.ADMIN_USERNAME)
        result = await session.execute(stmt)
        user = result.scalars().first()

        admin_email = (settings.ADMIN_EMAIL or "").strip() or f"admin@{settings.DOMAIN}"
        if not user:
            from backend.app.models import utcnow

            pw_hash = hash_secret(settings.ADMIN_PASSWORD)
            pin_hash = hash_secret(settings.VAULT_PIN)
            admin = User(
                username=settings.ADMIN_USERNAME,
                email=admin_email,
                password_hash=pw_hash,
                role="admin",
                is_active=True,
                vault_pin_hash=pin_hash,
                email_verified_at=utcnow(),
            )
            session.add(admin)
            await session.commit()
        else:
            updated = False
            if getattr(user, "email_verified_at", None) is None:
                from backend.app.models import utcnow

                user.email_verified_at = utcnow()
                updated = True
            if not getattr(user, "email", None):
                user.email = admin_email
                updated = True
            if getattr(user, "role", None) != "admin":
                user.role = "admin"
                updated = True
            if not getattr(user, "is_active", True):
                user.is_active = True
                updated = True
            # ADMIN_PASSWORD only applies when the account is created: re-applying it here would
            # undo a password reset. To recover access, run backend/scripts/reset_admin_password.py.
            if not (user.vault_pin_hash or "").strip():
                user.vault_pin_hash = hash_secret(settings.VAULT_PIN)
                updated = True
            if updated:
                await session.commit()
