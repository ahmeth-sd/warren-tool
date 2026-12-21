"""investor profile revisions, decision journal and contextual prompts

Revision ID: 0006_investor_memory
Revises: 0005_portfolio_ledger
Create Date: 2026-12-21 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0006_investor_memory"
down_revision: str | Sequence[str] | None = "0005_portfolio_ledger"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_RISK_TOLERANCES = "('low', 'moderate', 'high')"
_HORIZONS = "('short', 'medium', 'long')"
_LIQUIDITY_NEEDS = "('low', 'medium', 'high')"
_PROFILE_CHANGE_SOURCES = "('manual_edit', 'self_assessment')"
_DECISION_STATUSES = "('open', 'closed')"
_DECISION_CHANGE_TYPES = "('initial', 'updated', 'view_changed', 'closed')"
_PROMPT_TYPES = "('decision_review_due', 'new_position_rationale')"
_PROMPT_ACTIONS = "('snoozed', 'dismissed')"


def upgrade() -> None:
    op.create_table(
        "investor_profile_revisions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("risk_tolerance", sa.String(length=20), nullable=False),
        sa.Column("investment_horizon", sa.String(length=20), nullable=False),
        sa.Column("liquidity_need", sa.String(length=20), nullable=False),
        sa.Column("objectives", sa.Text(), nullable=True),
        sa.Column("constraints", sa.Text(), nullable=True),
        sa.Column("change_source", sa.String(length=20), nullable=False),
        sa.Column("change_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name="pk_investor_profile_revisions"),
        sa.UniqueConstraint("version_no", name="uq_investor_profile_revisions_version"),
        sa.CheckConstraint(
            f"risk_tolerance IN {_RISK_TOLERANCES}", name="risk_tolerance"
        ),
        sa.CheckConstraint(
            f"investment_horizon IN {_HORIZONS}", name="investment_horizon"
        ),
        sa.CheckConstraint(f"liquidity_need IN {_LIQUIDITY_NEEDS}", name="liquidity_need"),
        sa.CheckConstraint(
            f"change_source IN {_PROFILE_CHANGE_SOURCES}", name="change_source"
        ),
        sa.CheckConstraint("version_no > 0", name="version_positive"),
        sa.CheckConstraint(
            "objectives IS NULL OR (length(objectives) > 0 AND length(objectives) <= 500)",
            name="objectives_length",
        ),
        sa.CheckConstraint(
            "constraints IS NULL OR (length(constraints) > 0 AND length(constraints) <= 500)",
            name="constraints_length",
        ),
        sa.CheckConstraint(
            "change_note IS NULL OR (length(change_note) > 0 AND length(change_note) <= 500)",
            name="change_note_length",
        ),
    )

    op.create_table(
        "decision_entries",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("instrument_id", sa.Integer(), nullable=True),
        sa.Column("manual_asset_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=10), nullable=False, server_default="open"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name="pk_decision_entries"),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instruments.id"],
            name="fk_decision_entries_instrument_id_instruments",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["manual_asset_id"],
            ["manual_assets.id"],
            name="fk_decision_entries_manual_asset_id_manual_assets",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(f"status IN {_DECISION_STATUSES}", name="status"),
        sa.CheckConstraint(
            "NOT (instrument_id IS NOT NULL AND manual_asset_id IS NOT NULL)",
            name="single_target_reference",
        ),
    )
    op.create_index("ix_decision_entries_status", "decision_entries", ["status"])
    op.create_index("ix_decision_entries_instrument_id", "decision_entries", ["instrument_id"])
    op.create_index(
        "ix_decision_entries_manual_asset_id", "decision_entries", ["manual_asset_id"]
    )

    op.create_table(
        "decision_revisions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("decision_id", sa.Integer(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("thesis", sa.Text(), nullable=False),
        sa.Column("expectation", sa.Text(), nullable=True),
        sa.Column("review_date", sa.Date(), nullable=True),
        sa.Column("change_type", sa.String(length=20), nullable=False),
        sa.Column("change_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name="pk_decision_revisions"),
        sa.ForeignKeyConstraint(
            ["decision_id"],
            ["decision_entries.id"],
            name="fk_decision_revisions_decision_id_decision_entries",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "decision_id", "version_no", name="uq_decision_revisions_version"
        ),
        sa.CheckConstraint(
            f"change_type IN {_DECISION_CHANGE_TYPES}", name="change_type"
        ),
        sa.CheckConstraint("version_no > 0", name="version_positive"),
        sa.CheckConstraint(
            "length(thesis) > 0 AND length(thesis) <= 1000", name="thesis_length"
        ),
        sa.CheckConstraint(
            "expectation IS NULL OR (length(expectation) > 0 AND length(expectation) <= 1000)",
            name="expectation_length",
        ),
        sa.CheckConstraint(
            "change_reason IS NULL OR "
            "(length(change_reason) > 0 AND length(change_reason) <= 1000)",
            name="change_reason_length",
        ),
    )
    op.create_index("ix_decision_revisions_decision_id", "decision_revisions", ["decision_id"])

    op.create_table(
        "investor_settings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "contextual_prompts_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name="pk_investor_settings"),
        sa.CheckConstraint("id = 1", name="singleton_id"),
    )

    op.create_table(
        "prompt_dismissals",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("prompt_type", sa.String(length=40), nullable=False),
        sa.Column("target_key", sa.String(length=120), nullable=False),
        sa.Column("condition_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column("snoozed_until", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name="pk_prompt_dismissals"),
        sa.UniqueConstraint(
            "prompt_type", "target_key", name="uq_prompt_dismissals_target"
        ),
        sa.CheckConstraint(f"prompt_type IN {_PROMPT_TYPES}", name="prompt_type"),
        sa.CheckConstraint(f"action IN {_PROMPT_ACTIONS}", name="action"),
        sa.CheckConstraint(
            "(action = 'snoozed' AND snoozed_until IS NOT NULL) "
            "OR (action = 'dismissed' AND snoozed_until IS NULL)",
            name="snooze_consistency",
        ),
    )

    # A CHECK constraint cannot compare old and new row values; this trigger
    # enforces the one-way open -> closed lifecycle at the SQLite level.
    op.execute(
        "CREATE TRIGGER trg_decision_entries_no_reopen "
        "BEFORE UPDATE OF status ON decision_entries "
        "WHEN OLD.status = 'closed' AND NEW.status != 'closed' "
        "BEGIN "
        "SELECT RAISE(ABORT, 'closed decision cannot be reopened'); "
        "END"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_decision_entries_no_reopen")
    op.drop_table("prompt_dismissals")
    op.drop_table("investor_settings")
    op.drop_index("ix_decision_revisions_decision_id", table_name="decision_revisions")
    op.drop_table("decision_revisions")
    op.drop_index("ix_decision_entries_manual_asset_id", table_name="decision_entries")
    op.drop_index("ix_decision_entries_instrument_id", table_name="decision_entries")
    op.drop_index("ix_decision_entries_status", table_name="decision_entries")
    op.drop_table("decision_entries")
    op.drop_table("investor_profile_revisions")
