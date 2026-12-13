"""Snapshot builder tests: sufficiency, metadata, rounding, determinism."""

from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.analysis.indicators import DailyBar
from app.analysis.snapshot import InstrumentIdentity, build_snapshot
from app.analysis.support_resistance import SupportResistanceConfig

START = date(2024, 1, 1)
GENERATED = datetime(2024, 6, 1, 12, 0, 0)
IDENTITY = InstrumentIdentity(instrument_id=7, symbol="AAPL", exchange="NASDAQ", currency="USD")


def constant_bars(n: int, close: float = 100.0) -> list[DailyBar]:
    return [
        DailyBar(
            bar_date=START + timedelta(days=i),
            open=close,
            high=close + 1.0,
            low=close - 1.0,
            close=close,
        )
        for i in range(n)
    ]


def build(
    bars: list[DailyBar],
    generated_at: datetime = GENERATED,
    config: SupportResistanceConfig | None = None,
):
    return build_snapshot(
        IDENTITY,
        bars,
        source_provider="yfinance",
        data_delay_note="End-of-day data may be delayed.",
        generated_at=generated_at,
        support_resistance_config=config,
    )


def test_zero_bars_insufficient_snapshot() -> None:
    snapshot = build([])
    assert snapshot.data_sufficiency == "insufficient"
    assert snapshot.as_of_bar_date is None
    assert snapshot.last_close is None
    assert snapshot.bar_count == 0
    assert snapshot.first_bar_date is None
    assert snapshot.indicators.sma_20 is None
    assert snapshot.indicators.macd.line is None
    assert snapshot.indicators.macd.signal is None
    assert snapshot.indicators.bollinger_bands.upper is None
    assert snapshot.indicators.atr_14 is None
    assert snapshot.support_resistance.supports == []
    assert "no_daily_bars" in snapshot.warnings


def test_one_bar_partial_with_coded_warnings() -> None:
    snapshot = build(constant_bars(1))
    assert snapshot.data_sufficiency == "partial"
    assert snapshot.last_close == pytest.approx(100.0)
    assert snapshot.as_of_bar_date == START
    assert snapshot.indicators.sma_20 is None
    assert "insufficient_bars_for_sma_20" in snapshot.warnings
    assert "insufficient_bars_for_sma_200" in snapshot.warnings
    assert "insufficient_bars_for_rsi_14" in snapshot.warnings
    assert "no_support_resistance_levels" in snapshot.warnings


def test_199_bars_partial_200_bars_sufficient() -> None:
    partial = build(constant_bars(199))
    assert partial.data_sufficiency == "partial"
    assert partial.indicators.sma_200 is None
    assert partial.indicators.ema_50 is not None
    assert "insufficient_bars_for_sma_200" in partial.warnings

    sufficient = build(constant_bars(200))
    assert sufficient.data_sufficiency == "sufficient"
    assert sufficient.indicators.sma_200 == pytest.approx(100.0)
    assert sufficient.indicators.ema_12 is not None
    assert sufficient.indicators.ema_26 is not None
    assert sufficient.indicators.ema_50 is not None
    assert sufficient.indicators.rsi_14 is not None
    assert sufficient.indicators.macd.line is not None
    assert sufficient.indicators.macd.signal is not None
    assert sufficient.indicators.macd.histogram is not None
    assert sufficient.indicators.bollinger_bands.basis is not None
    assert sufficient.indicators.bollinger_bands.upper is not None
    assert sufficient.indicators.bollinger_bands.lower is not None
    assert sufficient.indicators.atr_14 is not None
    # No pivots in a flat series: S/R empty is a warning, not insufficiency.
    assert sufficient.support_resistance.supports == []
    assert "no_support_resistance_levels" in sufficient.warnings
    assert "insufficient_bars_for_sma_200" not in sufficient.warnings


def test_metadata_and_methods_are_carried() -> None:
    snapshot = build(constant_bars(3))
    assert snapshot.schema_version == "1.0.0"
    assert snapshot.instrument_id == 7
    assert snapshot.symbol == "AAPL"
    assert snapshot.exchange == "NASDAQ"
    assert snapshot.currency == "USD"
    assert snapshot.timeframe == "1d"
    assert snapshot.price_basis == "raw_ohlc"
    assert snapshot.source_provider == "yfinance"
    assert snapshot.data_delay_note == "End-of-day data may be delayed."
    assert snapshot.bar_count == 3
    assert snapshot.first_bar_date == START
    assert snapshot.methods.rsi_smoothing == "wilder"
    assert snapshot.methods.atr_smoothing == "wilder"
    assert snapshot.methods.bollinger_stddev == "population"
    assert snapshot.methods.ema_seed == "sma"
    assert snapshot.parameters.sma_periods == [20, 50, 200]
    assert snapshot.parameters.ema_periods == [12, 26, 50]
    assert snapshot.parameters.macd_fast == 12
    assert snapshot.parameters.macd_slow == 26
    assert snapshot.parameters.macd_signal == 9
    assert snapshot.parameters.bollinger_period == 20
    assert snapshot.parameters.bollinger_multiplier == 2.0
    assert snapshot.parameters.atr_period == 14
    assert snapshot.parameters.support_resistance.pivot_left == 5
    assert snapshot.parameters.support_resistance.pivot_right == 5
    assert snapshot.parameters.support_resistance.lookback_bars == 250
    assert snapshot.generated_at == GENERATED


def test_snapshot_rounds_to_six_decimals() -> None:
    bars = constant_bars(1, close=100.1234567)
    snapshot = build(bars)
    assert snapshot.last_close == 100.123457


def test_json_serialization_round_trip() -> None:
    snapshot = build(constant_bars(200))
    payload = json.loads(snapshot.model_dump_json())
    assert payload["data_sufficiency"] == "sufficient"
    assert payload["as_of_bar_date"] == (START + timedelta(days=199)).isoformat()
    assert payload["indicators"]["sma_200"] == pytest.approx(100.0)


def test_same_input_same_snapshot_except_generated_at() -> None:
    bars = constant_bars(200)
    first = build(bars, generated_at=datetime(2024, 6, 1, 10, 0, 0))
    second = build(bars, generated_at=datetime(2024, 6, 2, 10, 0, 0))
    first_data = first.model_dump()
    second_data = second.model_dump()
    assert first_data.pop("generated_at") == datetime(2024, 6, 1, 10, 0, 0)
    second_data.pop("generated_at")
    assert first_data == second_data


def test_build_snapshot_rejects_invalid_bars_instead_of_emitting_values() -> None:
    # Duck-typed bars bypass DailyBar construction; the builder guard must
    # still reject non-finite/inconsistent input instead of producing a
    # "sufficient" snapshot with NaN/inf values.
    base = {
        "bar_date": START,
        "open": 100.0,
        "high": 101.0,
        "low": 99.0,
        "close": 100.0,
        "volume": 1_000_000,
        "adj_close": 100.0,
    }
    for override in (
        {"close": math.nan},
        {"high": math.inf},
        {"low": -math.inf},
        {"close": -1.0},
        {"low": 101.0},
        {"volume": -1},
        {"adj_close": math.inf},
    ):
        bar = SimpleNamespace(**{**base, **override})
        with pytest.raises(ValueError):
            build_snapshot(
                IDENTITY,
                [bar],  # type: ignore[list-item]
                source_provider="yfinance",
                data_delay_note=None,
                generated_at=GENERATED,
            )


def test_snapshot_keeps_only_three_nearest_levels_per_side() -> None:
    # Dips at 80(x2), 85, 70, 90 with last close 97: nearest supports are
    # 90, 85, 80 -- the strongest zone (80, touches=2) is kept by proximity
    # ranking here, the farthest (70) is dropped from the snapshot.
    # Percent-only tolerance (ATR factor 0) keeps the crafted levels separate.
    n = 51
    bars = []
    dip_lows = {5: 80.0, 15: 80.0, 25: 85.0, 35: 70.0, 45: 90.0}
    for i in range(n):
        low = dip_lows.get(i, 95.0)
        bars.append(
            DailyBar(
                bar_date=START + timedelta(days=i),
                open=97.0,
                high=102.0,
                low=low,
                close=97.0,
            )
        )
    snapshot = build(bars, config=SupportResistanceConfig(tolerance_atr_factor=0.0))
    levels = [zone.level for zone in snapshot.support_resistance.supports]
    assert levels == [90.0, 85.0, 80.0]
    nearest_80 = snapshot.support_resistance.supports[2]
    assert nearest_80.touches == 2
    assert nearest_80.zone_low == 80.0
    assert nearest_80.zone_high == 80.0
