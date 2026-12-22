"""Archived M9.2 approved portfolio review reports and their approved payloads."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PortfolioReviewReport(Base):
    """Persist an approved, minimized portfolio review and its exact payload."""

    __tablename__ = "portfolio_review_reports"
    __table_args__ = (
        CheckConstraint(
            "reporting_currency IN ('TRY', 'USD', 'EUR')",
            name="reporting_currency",
        ),
        CheckConstraint("length(payload_hash) = 64", name="payload_hash_length"),
        CheckConstraint(
            "include_absolute_amounts IN (0, 1)",
            name="include_absolute_amounts_bool",
        ),
        Index("ix_portfolio_review_reports_payload_hash", "payload_hash"),
        Index("ix_portfolio_review_reports_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    reporting_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    profile_revision_id: Mapped[int | None] = mapped_column(
        ForeignKey("investor_profile_revisions.id", ondelete="RESTRICT"),
        nullable=True,
    )
    decision_revision_ids: Mapped[list[int]] = mapped_column(JSON, nullable=False)
    included_optional_fields: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    include_absolute_amounts: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_name: Mapped[str] = mapped_column(String(50), nullable=False)
    model_name: Mapped[str] = mapped_column(String(100), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(50), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(50), nullable=False)
    input_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    report_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    report_markdown: Mapped[str] = mapped_column(Text, nullable=False)
    consent_confirmed_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
    )
