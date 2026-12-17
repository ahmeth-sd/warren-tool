"""Provider-independent market data contracts."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol

from app.timeframes import Timeframe


@dataclass(frozen=True, slots=True)
class ProviderBar:
    """A single normalized bar returned by a market data provider.

    ``bar_date`` is always the provider-local calendar date.  Intraday bars
    additionally carry the timezone-aware provider timestamp in
    ``bar_timestamp`` exactly as returned by the provider (no UTC/local
    conversion or date shifting).
    """

    bar_date: date
    open: float
    high: float
    low: float
    close: float
    adj_close: float | None
    volume: int
    bar_timestamp: datetime | None = None


@dataclass(frozen=True, slots=True)
class SymbolMetadata:
    """Provider-reported identity data used to verify a symbol mapping."""

    provider_symbol: str
    currency: str | None
    exchange: str | None
    exchange_name: str | None
    timezone: str | None
    name: str | None
    last_price: float | None


class MarketDataProviderError(Exception):
    """Base error for provider failures translated by the application."""


class ProviderUnavailableError(MarketDataProviderError):
    """Raised when the provider cannot be reached or returns a failure."""


class SymbolNotFoundError(MarketDataProviderError):
    """Raised when the provider does not recognize a symbol."""


class EmptyProviderDataError(MarketDataProviderError):
    """Raised when the provider returns no rows for a valid request."""


class InvalidProviderDataError(MarketDataProviderError):
    """Raised when provider payload is missing required columns or values."""


class MarketDataProvider(Protocol):
    """Minimal provider interface used by symbol verification and sync."""

    name: str

    def fetch_bars(
        self,
        provider_symbol: str,
        timeframe: Timeframe,
        start: date | None = None,
    ) -> list[ProviderBar]:
        """Return provider-native bars for a symbol (no resampling)."""
        ...

    def fetch_metadata(self, provider_symbol: str) -> SymbolMetadata:
        """Return provider metadata used to verify an instrument mapping."""
        ...
