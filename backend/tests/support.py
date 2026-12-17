"""Shared fakes and helpers for market data tests."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime

from app.providers.base import (
    ProviderBar,
    SymbolMetadata,
    Timeframe,
)


def make_bar(
    bar_date: date = date(2024, 1, 2),
    *,
    open: float = 100.0,
    high: float = 105.0,
    low: float = 99.0,
    close: float = 104.0,
    adj_close: float | None = 104.0,
    volume: int = 1_000_000,
    bar_timestamp: datetime | None = None,
) -> ProviderBar:
    """Build a valid provider bar with sensible defaults."""
    return ProviderBar(
        bar_date=bar_date,
        open=open,
        high=high,
        low=low,
        close=close,
        adj_close=adj_close,
        volume=volume,
        bar_timestamp=bar_timestamp,
    )


_DEFAULT_NAMES = {
    "AAPL": "Apple Inc.",
    "MSFT": "Microsoft Corporation",
    "NVDA": "NVIDIA Corporation",
    "QQQ": "Invesco QQQ Trust",
    "SMH": "VanEck Semiconductor ETF",
    "SPY": "SPDR S&P 500 ETF Trust",
}


def default_metadata(symbol: str = "AAPL") -> SymbolMetadata:
    """Return provider metadata that matches a US NASDAQ instrument."""
    return SymbolMetadata(
        provider_symbol=symbol,
        currency="USD",
        exchange="NMS",
        exchange_name="NasdaqGS",
        timezone="America/New_York",
        name=_DEFAULT_NAMES.get(symbol, "Apple Inc."),
        last_price=104.0,
    )


@dataclass
class FakeProvider:
    """Deterministic provider used instead of real yfinance network calls."""

    name: str = "yfinance"
    metadata: SymbolMetadata | None = None
    bars: list[ProviderBar] = field(default_factory=list)
    bars_by_timeframe: dict[str, list[ProviderBar]] = field(default_factory=dict)
    bar_error: Exception | None = None
    metadata_error: Exception | None = None
    bars_factory: Callable[[str, Timeframe, date | None], list[ProviderBar]] | None = None
    bar_requests: list[tuple[str, Timeframe, date | None]] = field(default_factory=list)
    metadata_requests: list[str] = field(default_factory=list)

    def fetch_bars(
        self,
        provider_symbol: str,
        timeframe: Timeframe,
        start: date | None = None,
    ) -> list[ProviderBar]:
        self.bar_requests.append((provider_symbol, timeframe, start))
        if self.bar_error is not None:
            raise self.bar_error
        if self.bars_factory is not None:
            return list(self.bars_factory(provider_symbol, timeframe, start))
        if timeframe in self.bars_by_timeframe:
            return list(self.bars_by_timeframe[timeframe])
        return list(self.bars)

    def fetch_metadata(self, provider_symbol: str) -> SymbolMetadata:
        self.metadata_requests.append(provider_symbol)
        if self.metadata_error is not None:
            raise self.metadata_error
        if self.metadata is not None:
            return self.metadata
        return default_metadata(provider_symbol)
