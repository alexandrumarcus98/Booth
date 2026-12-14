"""add persistent release_cache table and FTS5 trigram index (P14 Step 3)

Revision ID: 9c4a1e7b2f8d
Revises: 6265bb4b45dd
Create Date: 2026-12-14 13:32:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9c4a1e7b2f8d"
down_revision: str | Sequence[str] | None = "6265bb4b45dd"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create release_cache table, trigram FTS5 virtual table, and sync triggers."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("release_cache"):
        op.create_table(
            "release_cache",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("guid", sa.String(length=512), nullable=False),
            sa.Column("normalized_title", sa.String(length=512), nullable=False),
            sa.Column("indexer", sa.String(length=128), nullable=False),
            sa.Column("category", sa.String(length=64), nullable=False),
            sa.Column("is_adult", sa.Boolean(), server_default=sa.false(), nullable=False),
            sa.Column("size", sa.BigInteger(), nullable=False),
            sa.Column("seeders", sa.Integer(), nullable=False),
            sa.Column("publish_date", sa.String(length=64), nullable=True),
            sa.Column("payload", sa.Text(), nullable=False),
            sa.Column("first_seen", sa.DateTime(), nullable=False),
            sa.Column("last_seen", sa.DateTime(), nullable=False),
            sa.Column("last_query", sa.String(length=512), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
    existing_indexes = {idx["name"] for idx in inspector.get_indexes("release_cache")}
    index_specs = (
        ("ix_release_cache_id", ["id"], False),
        ("ix_release_cache_guid", ["guid"], True),
        ("ix_release_cache_normalized_title", ["normalized_title"], False),
        ("ix_release_cache_is_adult", ["is_adult"], False),
        ("ix_release_cache_last_seen", ["last_seen"], False),
        ("ix_release_cache_last_query", ["last_query"], False),
    )
    for name, cols, unique in index_specs:
        if name not in existing_indexes:
            op.create_index(name, "release_cache", cols, unique=unique)

    op.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS release_cache_fts USING fts5(
            normalized_title,
            content='release_cache',
            content_rowid='id',
            tokenize='trigram'
        )
        """
    )
    op.execute(
        """
        CREATE TRIGGER IF NOT EXISTS release_cache_ai AFTER INSERT ON release_cache BEGIN
            INSERT INTO release_cache_fts(rowid, normalized_title) VALUES (new.id, new.normalized_title);
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER IF NOT EXISTS release_cache_ad AFTER DELETE ON release_cache BEGIN
            INSERT INTO release_cache_fts(release_cache_fts, rowid, normalized_title)
            VALUES('delete', old.id, old.normalized_title);
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER IF NOT EXISTS release_cache_au AFTER UPDATE ON release_cache BEGIN
            INSERT INTO release_cache_fts(release_cache_fts, rowid, normalized_title)
            VALUES('delete', old.id, old.normalized_title);
            INSERT INTO release_cache_fts(rowid, normalized_title) VALUES (new.id, new.normalized_title);
        END
        """
    )


def downgrade() -> None:
    """Drop release_cache triggers, FTS5 table, and base table."""
    op.execute("DROP TRIGGER IF EXISTS release_cache_au")
    op.execute("DROP TRIGGER IF EXISTS release_cache_ad")
    op.execute("DROP TRIGGER IF EXISTS release_cache_ai")
    op.execute("DROP TABLE IF EXISTS release_cache_fts")
    op.drop_index("ix_release_cache_last_query", table_name="release_cache")
    op.drop_index("ix_release_cache_last_seen", table_name="release_cache")
    op.drop_index("ix_release_cache_is_adult", table_name="release_cache")
    op.drop_index("ix_release_cache_normalized_title", table_name="release_cache")
    op.drop_index("ix_release_cache_guid", table_name="release_cache")
    op.drop_index("ix_release_cache_id", table_name="release_cache")
    op.drop_table("release_cache")
