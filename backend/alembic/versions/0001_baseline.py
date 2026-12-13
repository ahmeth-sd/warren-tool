"""Create the Alembic baseline revision.

Revision ID: 0001_baseline
Revises:
Create Date: 2026-12-13

The baseline intentionally creates no tables. Core domain tables are added in
later M1.1 slices.
"""

revision = "0001_baseline"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the baseline migration (no-op)."""


def downgrade() -> None:
    """Revert the baseline migration (no-op)."""
