"""add library_items_trigram FTS5 table for typo-tolerant suggestions (P14 Step 5)

Revision ID: a1b2c3d4e5f6
Revises: 9c4a1e7b2f8d
Create Date: 2026-12-21 13:21:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a1b2c3d4e5f6"
down_revision: str | Sequence[str] | None = "9c4a1e7b2f8d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create library_items_trigram FTS5 virtual table and populate if library_items exists."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("library_items"):
        return

    op.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS library_items_trigram USING fts5(
            title,
            clean_title,
            content='library_items',
            content_rowid='id',
            tokenize='trigram'
        )
        """
    )
    op.execute("INSERT INTO library_items_trigram(library_items_trigram) VALUES('rebuild')")


def downgrade() -> None:
    """Drop library_items_trigram FTS5 virtual table."""
    op.execute("DROP TABLE IF EXISTS library_items_trigram")
