"""Shared constants for the M9.1 investor profile and decision journal domain."""

from __future__ import annotations

from typing import Final

RISK_TOLERANCES: Final[tuple[str, ...]] = ("low", "moderate", "high")
INVESTMENT_HORIZONS: Final[tuple[str, ...]] = ("short", "medium", "long")
LIQUIDITY_NEEDS: Final[tuple[str, ...]] = ("low", "medium", "high")
PROFILE_CHANGE_SOURCES: Final[tuple[str, ...]] = ("manual_edit", "self_assessment")

DECISION_STATUSES: Final[tuple[str, ...]] = ("open", "closed")
DECISION_CHANGE_TYPES: Final[tuple[str, ...]] = ("initial", "updated", "view_changed", "closed")

PROMPT_TYPES: Final[tuple[str, ...]] = (
    "decision_review_due",
    "new_position_rationale",
)
PROMPT_ACTIONS: Final[tuple[str, ...]] = ("snoozed", "dismissed")

PROFILE_TEXT_MAX_LENGTH: Final[int] = 500
DECISION_TEXT_MAX_LENGTH: Final[int] = 1000
PROMPT_SNOOZE_DAYS: Final[int] = 7
PROMPT_RULE_VERSION: Final[str] = "1"
