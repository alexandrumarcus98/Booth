import asyncio
from logging.config import fileConfig

from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from alembic import context
from backend.app.config import settings
from backend.app.models import Base

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging unless programmatic caller disabled it.
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name)

configured_url = config.get_main_option("sqlalchemy.url") or ""
if not configured_url or configured_url.startswith("driver://"):
    config.set_main_option("sqlalchemy.url", settings.DATABASE_URL)

target_metadata = Base.metadata

_FTS_AND_MIRROR_TABLES = frozenset(
    {
        "library_items",
        "library_items_fts",
        "library_items_fts_config",
        "library_items_fts_data",
        "library_items_fts_docsize",
        "library_items_fts_idx",
        "library_items_trigram",
        "library_items_trigram_config",
        "library_items_trigram_data",
        "library_items_trigram_docsize",
        "library_items_trigram_idx",
        "release_cache_fts",
        "release_cache_fts_config",
        "release_cache_fts_data",
        "release_cache_fts_docsize",
        "release_cache_fts_idx",
        "sqlite_sequence",
    }
)


_LEGACY_DESC_INDEXES = frozenset(
    {
        "ix_audit_logs_created_at",
        "ix_grab_history_created_at",
        "ix_search_logs_created_at",
    }
)


def _include_object(obj, name, type_, reflected, compare_to) -> bool:
    """Ignore raw-SQL FTS5 mirror tables and legacy DESC indexes during Alembic autogenerate."""
    if type_ == "table" and name in _FTS_AND_MIRROR_TABLES:
        return False
    if type_ == "index" and name in _LEGACY_DESC_INDEXES:
        return False
    return not (
        type_ == "index" and getattr(obj, "table", None) is not None and obj.table.name in _FTS_AND_MIRROR_TABLES
    )


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
        include_object=_include_object,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_as_batch=True,
        include_object=_include_object,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """In this scenario we need to create an Engine and associate a connection with the context."""
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    connectable = config.attributes.get("connection", None)
    if connectable is None:
        asyncio.run(run_async_migrations())
    else:
        do_run_migrations(connectable)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
