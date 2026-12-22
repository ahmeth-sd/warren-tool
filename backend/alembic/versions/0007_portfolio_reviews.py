"""approved portfolio and investor profile AI review reports

Revision ID: 0007_portfolio_reviews
Revises: 0006_investor_memory
Create Date: 2026-12-21 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0007_portfolio_reviews"
down_revision: str | Sequence[str] | None = "0006_investor_memory"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "portfolio_review_reports",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("reporting_currency", sa.String(length=3), nullable=False),
        sa.Column("profile_revision_id", sa.Integer(), nullable=True),
        sa.Column("decision_revision_ids", sa.JSON(), nullable=False),
        sa.Column("included_optional_fields", sa.JSON(), nullable=False),
        sa.Column(
            "include_absolute_amounts",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("provider_name", sa.String(length=50), nullable=False),
        sa.Column("model_name", sa.String(length=100), nullable=False),
        sa.Column("prompt_version", sa.String(length=50), nullable=False),
        sa.Column("schema_version", sa.String(length=50), nullable=False),
        sa.Column("input_snapshot_json", sa.JSON(), nullable=False),
        sa.Column("report_json", sa.JSON(), nullable=False),
        sa.Column("report_markdown", sa.Text(), nullable=False),
        sa.Column("consent_confirmed_at", sa.DateTime(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name="pk_portfolio_review_reports"),
        sa.ForeignKeyConstraint(
            ["profile_revision_id"],
            ["investor_profile_revisions.id"],
            name="fk_portfolio_review_reports_profile_revision_id_investor_profile_revisions",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "reporting_currency IN ('TRY', 'USD', 'EUR')",
            name="reporting_currency",
        ),
        sa.CheckConstraint("length(payload_hash) = 64", name="payload_hash_length"),
        sa.CheckConstraint(
            "include_absolute_amounts IN (0, 1)",
            name="include_absolute_amounts_bool",
        ),
    )
    op.create_index(
        "ix_portfolio_review_reports_payload_hash",
        "portfolio_review_reports",
        ["payload_hash"],
    )
    op.create_index(
        "ix_portfolio_review_reports_created_at",
        "portfolio_review_reports",
        ["created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_portfolio_review_reports_created_at",
        table_name="portfolio_review_reports",
    )
    op.drop_index(
        "ix_portfolio_review_reports_payload_hash",
        table_name="portfolio_review_reports",
    )
    op.drop_table("portfolio_review_reports")
