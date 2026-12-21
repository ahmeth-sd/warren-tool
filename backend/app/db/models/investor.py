"""Investor profile revisions, optional decision journal and contextual prompts."""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.investor_constants import (
    DECISION_CHANGE_TYPES,
    DECISION_STATUSES,
    INVESTMENT_HORIZONS,
    LIQUIDITY_NEEDS,
    PROFILE_CHANGE_SOURCES,
    PROMPT_ACTIONS,
    PROMPT_TYPES,
    RISK_TOLERANCES,
)

if TYPE_CHECKING:
    from app.db.models.instrument import Instrument
    from app.db.models.manual_asset import ManualAsset


def _sql_in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


class InvestorProfileRevision(Base):
    """Append-only investor profile revision; latest version is the current profile."""

    __tablename__ = "investor_profile_revisions"
    __table_args__ = (
        UniqueConstraint("version_no", name="uq_investor_profile_revisions_version"),
        CheckConstraint(_sql_in("risk_tolerance", RISK_TOLERANCES), name="risk_tolerance"),
        CheckConstraint(
            _sql_in("investment_horizon", INVESTMENT_HORIZONS), name="investment_horizon"
        ),
        CheckConstraint(_sql_in("liquidity_need", LIQUIDITY_NEEDS), name="liquidity_need"),
        CheckConstraint(_sql_in("change_source", PROFILE_CHANGE_SOURCES), name="change_source"),
        CheckConstraint("version_no > 0", name="version_positive"),
        CheckConstraint(
            "objectives IS NULL OR (length(objectives) > 0 AND length(objectives) <= 500)",
            name="objectives_length",
        ),
        CheckConstraint(
            "constraints IS NULL OR (length(constraints) > 0 AND length(constraints) <= 500)",
            name="constraints_length",
        ),
        CheckConstraint(
            "change_note IS NULL OR (length(change_note) > 0 AND length(change_note) <= 500)",
            name="change_note_length",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    version_no: Mapped[int] = mapped_column(nullable=False)
    risk_tolerance: Mapped[str] = mapped_column(String(20), nullable=False)
    investment_horizon: Mapped[str] = mapped_column(String(20), nullable=False)
    liquidity_need: Mapped[str] = mapped_column(String(20), nullable=False)
    objectives: Mapped[str | None] = mapped_column(Text, nullable=True)
    constraints: Mapped[str | None] = mapped_column(Text, nullable=True)
    change_source: Mapped[str] = mapped_column(String(20), nullable=False)
    change_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )


class DecisionEntry(Base):
    """Stable identity and status for an optional investment decision entry."""

    __tablename__ = "decision_entries"
    __table_args__ = (
        CheckConstraint(_sql_in("status", DECISION_STATUSES), name="status"),
        CheckConstraint(
            "NOT (instrument_id IS NOT NULL AND manual_asset_id IS NOT NULL)",
            name="single_target_reference",
        ),
        Index("ix_decision_entries_status", "status"),
        Index("ix_decision_entries_instrument_id", "instrument_id"),
        Index("ix_decision_entries_manual_asset_id", "manual_asset_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    instrument_id: Mapped[int | None] = mapped_column(
        ForeignKey("instruments.id", ondelete="RESTRICT"), nullable=True
    )
    manual_asset_id: Mapped[int | None] = mapped_column(
        ForeignKey("manual_assets.id", ondelete="RESTRICT"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="open")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )

    instrument: Mapped[Instrument | None] = relationship(foreign_keys=[instrument_id])
    manual_asset: Mapped[ManualAsset | None] = relationship(foreign_keys=[manual_asset_id])
    revisions: Mapped[list[DecisionRevision]] = relationship(
        back_populates="decision",
        order_by="DecisionRevision.version_no",
        passive_deletes=True,
    )


class DecisionRevision(Base):
    """Append-only decision content revision; old rationale is never overwritten."""

    __tablename__ = "decision_revisions"
    __table_args__ = (
        UniqueConstraint("decision_id", "version_no", name="uq_decision_revisions_version"),
        CheckConstraint(_sql_in("change_type", DECISION_CHANGE_TYPES), name="change_type"),
        CheckConstraint("version_no > 0", name="version_positive"),
        CheckConstraint("length(thesis) > 0 AND length(thesis) <= 1000", name="thesis_length"),
        CheckConstraint(
            "expectation IS NULL OR (length(expectation) > 0 AND length(expectation) <= 1000)",
            name="expectation_length",
        ),
        CheckConstraint(
            "change_reason IS NULL OR "
            "(length(change_reason) > 0 AND length(change_reason) <= 1000)",
            name="change_reason_length",
        ),
        Index("ix_decision_revisions_decision_id", "decision_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    decision_id: Mapped[int] = mapped_column(
        ForeignKey("decision_entries.id", ondelete="RESTRICT"), nullable=False
    )
    version_no: Mapped[int] = mapped_column(nullable=False)
    thesis: Mapped[str] = mapped_column(Text, nullable=False)
    expectation: Mapped[str | None] = mapped_column(Text, nullable=True)
    review_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    change_type: Mapped[str] = mapped_column(String(20), nullable=False)
    change_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )

    decision: Mapped[DecisionEntry] = relationship(back_populates="revisions")


class InvestorSettings(Base):
    """Single-row preferences for the single-user local application."""

    __tablename__ = "investor_settings"
    __table_args__ = (CheckConstraint("id = 1", name="singleton_id"),)

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    contextual_prompts_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )


class PromptDismissal(Base):
    """Per-target snooze/dismiss state for deterministically computed prompts."""

    __tablename__ = "prompt_dismissals"
    __table_args__ = (
        UniqueConstraint("prompt_type", "target_key", name="uq_prompt_dismissals_target"),
        CheckConstraint(_sql_in("prompt_type", PROMPT_TYPES), name="prompt_type"),
        CheckConstraint(_sql_in("action", PROMPT_ACTIONS), name="action"),
        CheckConstraint(
            "(action = 'snoozed' AND snoozed_until IS NOT NULL) "
            "OR (action = 'dismissed' AND snoozed_until IS NULL)",
            name="snooze_consistency",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    prompt_type: Mapped[str] = mapped_column(String(40), nullable=False)
    target_key: Mapped[str] = mapped_column(String(120), nullable=False)
    condition_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    snoozed_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )
