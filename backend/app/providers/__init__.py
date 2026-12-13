"""Market data provider factory."""

from app.providers.base import MarketDataProvider
from app.providers.yahoo_finance import YahooFinanceProvider


def create_market_data_provider() -> MarketDataProvider:
    """Return the configured MVP market data provider."""
    return YahooFinanceProvider()
