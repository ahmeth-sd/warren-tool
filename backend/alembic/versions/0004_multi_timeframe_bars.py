"""multi-timeframe provider-native bars

Revision ID: 0004_multi_timeframe_bars
Revises: 0003_market_data_reports
Create Date: 2026-12-15 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0004_multi_timeframe_bars"
down_revision: str | Sequence[str] | None = "0003_market_data_reports"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TIMEFRAMES = (
    "1m",
    "2m",
    "5m",
    "15m",
    "30m",
    "1h",
    "90m",
    "1d",
    "5d",
    "1wk",
    "1mo",
    "3mo",
)
_TIMEFRAME_CHECK = "timeframe IN (" + ", ".join(f"'{code}'" for code in _TIMEFRAMES) + ")"
_LEGACY_TIMEFRAME_CHECK = "timeframe IN ('1d', '1wk')"


def upgrade() -> None:
    # 1. OHLCV bars: add provider timestamp identity while preserving every
    # existing 1d/1wk row (bar_date unchanged, bar_timestamp backfilled to the
    # same YYYY-MM-DD date string, so the existing M1 sync keys stay stable).
    op.add_column(
        "ohlcv_bars",
        sa.Column("bar_timestamp", sa.String(length=40), nullable=True),
    )
    op.execute(
        "UPDATE ohlcv_bars SET bar_timestamp = CAST(bar_date AS TEXT) "
        "WHERE bar_timestamp IS NULL"
    )
    with op.batch_alter_table("ohlcv_bars", schema=None, recreate="always") as batch_op:
        batch_op.alter_column(
            "bar_timestamp",
            existing_type=sa.String(length=40),
            nullable=False,
        )
        batch_op.drop_constraint("pk_ohlcv_bars", type_="primary")
        batch_op.create_primary_key(
            "pk_ohlcv_bars",
            ["instrument_id", "timeframe", "bar_timestamp"],
        )
        batch_op.drop_constraint("timeframe", type_="check")
        batch_op.create_check_constraint("timeframe", _TIMEFRAME_CHECK)

    # 2. Per-timeframe sync state: widen the timeframe CHECK and keep the last
    # provider timestamp for intraday bars.
    with op.batch_alter_table("sync_states", schema=None, recreate="always") as batch_op:
        batch_op.add_column(
            sa.Column("last_bar_timestamp", sa.String(length=40), nullable=True)
        )
        batch_op.drop_constraint("timeframe", type_="check")
        batch_op.create_check_constraint("timeframe", _TIMEFRAME_CHECK)

    # ai_reports intentionally keeps its existing ('1d', '1wk') CHECK: M6 does
    # not enable AI reports for any new timeframe.


def downgrade() -> None:
    # Rolling back removes rows/timeframes the M1 schema cannot represent while
    # preserving all existing 1d/1wk bars and their dates untouched.
    op.execute("DELETE FROM ohlcv_bars WHERE timeframe NOT IN ('1d', '1wk')")
    with op.batch_alter_table("ohlcv_bars", schema=None, recreate="always") as batch_op:
        batch_op.drop_constraint("pk_ohlcv_bars", type_="primary")
        batch_op.create_primary_key(
            "pk_ohlcv_bars",
            ["instrument_id", "timeframe", "bar_date"],
        )
        batch_op.drop_column("bar_timestamp")
        batch_op.drop_constraint("timeframe", type_="check")
        batch_op.create_check_constraint("timeframe", _LEGACY_TIMEFRAME_CHECK
        )

    op.execute("DELETE FROM sync_states WHERE timeframe NOT IN ('1d', '1wk')")
    with op.batch_alter_table("sync_states", schema=None, recreate="always") as batch_op:
        batch_op.drop_column("last_bar_timestamp")
        batch_op.drop_constraint("timeframe", type_="check")
        batch_op.create_check_constraint(
            "timeframe", _LEGACY_TIMEFRAME_CHECK
        )


