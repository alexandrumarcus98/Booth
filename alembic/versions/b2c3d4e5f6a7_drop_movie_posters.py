"""drop superseded movie_posters table (covered by title_facts)

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-12-31 18:15:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b2c3d4e5f6a7"
down_revision: str | Sequence[str] | None = "a1b2c3d4e5f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Drop movie_posters now that title_facts stores direct-movie posters."""
    op.execute("DROP TABLE IF EXISTS movie_posters")


def downgrade() -> None:
    """Recreate movie_posters table if rolling back."""
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS movie_posters (
            match_key TEXT NOT NULL,
            year INTEGER NOT NULL,
            filename TEXT NOT NULL DEFAULT '',
            checked_at REAL NOT NULL,
            PRIMARY KEY (match_key, year)
        )
        """
    )
