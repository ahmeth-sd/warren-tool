"""yfinance-backed market data provider."""

from dataclasses import replace
from datetime import date, timedelta
from typing import Any

import pandas as pd
import yfinance as yf

from app.providers.base import (
    EmptyProviderDataError,
    InvalidProviderDataError,
    ProviderBar,
    ProviderUnavailableError,
    SymbolMetadata,
    SymbolNotFoundError,
    Timeframe,
)


class YahooFinanceProvider:
    """Fetch daily and weekly EOD data from Yahoo Finance."""

    name = "yfinance"

    _DEFAULT_PERIODS = {"1d": "5y", "1wk": "10y"}
    _REQUIRED_COLUMNS = ("Open", "High", "Low", "Close", "Volume")

    def fetch_bars(
        self,
        provider_symbol: str,
        timeframe: Timeframe,
        start: date | None = None,
    ) -> list[ProviderBar]:
        """Return bars with raw OHLC and a separate adjusted close."""
        if timeframe == "1wk":
            return self._fetch_weekly_bars(provider_symbol, start)
        return self._fetch_daily_bars(provider_symbol, start)

    def _fetch_daily_bars(
        self,
        provider_symbol: str,
        start: date | None,
    ) -> list[ProviderBar]:
        return self._download(provider_symbol, "1d", start, self._DEFAULT_PERIODS["1d"])

    def _fetch_weekly_bars(
        self,
        provider_symbol: str,
        start: date | None,
    ) -> list[ProviderBar]:
        """Fetch Yahoo weekly bars and retime them to the last actual trading day.

        Yahoo labels weekly rows with the week's first day (usually Monday) in the
        exchange timezone. The provider pages both weekly and daily rows so each
        weekly bar can keep Yahoo's OHLCV values while receiving the date of the
        last daily bar in the same ISO week. This handles holiday-shortened weeks
        without assuming Friday and avoids weekend/timezone date drift.
        """
        effective_start = _week_start(start) if start is not None else None
        weekly = self._download(
            provider_symbol,
            "1wk",
            effective_start,
            self._DEFAULT_PERIODS["1wk"],
        )
        daily = self._download(
            provider_symbol,
            "1d",
            effective_start,
            self._DEFAULT_PERIODS["1wk"],
        )
        return _retime_weekly_bars(weekly, daily)

    def _download(
        self,
        provider_symbol: str,
        interval: str,
        start: date | None,
        period: str,
    ) -> list[ProviderBar]:
        """Fetch one Yahoo interval and convert the frame to provider bars."""
        ticker = yf.Ticker(provider_symbol)
        request: dict[str, Any] = {
            "interval": interval,
            "auto_adjust": False,
            "actions": False,
        }
        if start is None:
            request["period"] = period
        else:
            request["start"] = start.isoformat()

        try:
            frame = ticker.history(**request)
        except Exception as exc:
            raise ProviderUnavailableError(
                f"yfinance request failed for {provider_symbol!r}: {exc}"
            ) from exc

        if frame is None or frame.empty:
            raise EmptyProviderDataError(
                f"yfinance returned no {interval} data for {provider_symbol!r}"
            )

        missing = [column for column in self._REQUIRED_COLUMNS if column not in frame.columns]
        if missing:
            raise InvalidProviderDataError(
                f"yfinance response for {provider_symbol!r} is missing columns: "
                + ", ".join(missing)
            )

        has_adj_close = "Adj Close" in frame.columns
        by_date: dict[date, ProviderBar] = {}
        for timestamp, row in frame.iterrows():
            if pd.isna(timestamp):
                raise InvalidProviderDataError(
                    f"yfinance returned an invalid bar date for {provider_symbol!r}"
                )
            bar_date = timestamp.date()
            values = {column: row[column] for column in self._REQUIRED_COLUMNS}
            if any(pd.isna(value) for value in values.values()):
                raise InvalidProviderDataError(
                    f"yfinance returned missing OHLCV values for {provider_symbol!r} "
                    f"on {bar_date.isoformat()}"
                )
            try:
                adj_close: float | None = None
                if has_adj_close and not pd.isna(row["Adj Close"]):
                    adj_close = float(row["Adj Close"])
                by_date[bar_date] = ProviderBar(
                    bar_date=bar_date,
                    open=float(values["Open"]),
                    high=float(values["High"]),
                    low=float(values["Low"]),
                    close=float(values["Close"]),
                    adj_close=adj_close,
                    volume=int(values["Volume"]),
                )
            except (TypeError, ValueError) as exc:
                raise InvalidProviderDataError(
                    f"yfinance returned non-numeric OHLCV values for {provider_symbol!r} "
                    f"on {bar_date.isoformat()}"
                ) from exc

        return [by_date[bar_date] for bar_date in sorted(by_date)]

    def fetch_metadata(self, provider_symbol: str) -> SymbolMetadata:
        """Return currency, exchange, timezone and name reported by Yahoo."""
        ticker = yf.Ticker(provider_symbol)
        try:
            frame = ticker.history(period="5d", interval="1d", auto_adjust=False, actions=False)
        except Exception as exc:
            raise ProviderUnavailableError(
                f"yfinance metadata request failed for {provider_symbol!r}: {exc}"
            ) from exc

        try:
            metadata = dict(ticker.history_metadata or {})
        except Exception as exc:
            if frame is None or frame.empty:
                raise SymbolNotFoundError(
                    f"yfinance does not recognize symbol {provider_symbol!r}"
                ) from exc
            raise ProviderUnavailableError(
                f"yfinance metadata request failed for {provider_symbol!r}: {exc}"
            ) from exc

        if (frame is None or frame.empty) and not metadata:
            raise SymbolNotFoundError(f"yfinance does not recognize symbol {provider_symbol!r}")

        return SymbolMetadata(
            provider_symbol=provider_symbol,
            currency=_optional_string(metadata.get("currency")),
            exchange=_optional_string(metadata.get("exchangeName")),
            exchange_name=_optional_string(metadata.get("fullExchangeName")),
            timezone=_optional_string(
                metadata.get("exchangeTimezoneName") or metadata.get("timezone")
            ),
            name=_optional_string(metadata.get("longName") or metadata.get("shortName")),
            last_price=_optional_float(metadata.get("regularMarketPrice")),
        )


def _week_start(day: date) -> date:
    """Return the Monday starting the ISO week that contains ``day``."""
    return day - timedelta(days=day.weekday())


def _retime_weekly_bars(
    weekly_bars: list[ProviderBar],
    daily_bars: list[ProviderBar],
) -> list[ProviderBar]:
    """Replace each weekly label with the last daily date in its ISO week."""
    last_daily_by_week: dict[tuple[int, int], date] = {}
    for bar in daily_bars:
        iso = bar.bar_date.isocalendar()
        key = (iso.year, iso.week)
        if bar.bar_date > last_daily_by_week.get(key, date.min):
            last_daily_by_week[key] = bar.bar_date

    retimed: list[ProviderBar] = []
    for bar in weekly_bars:
        iso = bar.bar_date.isocalendar()
        last_daily = last_daily_by_week.get((iso.year, iso.week))
        if last_daily is None:
            raise InvalidProviderDataError(
                f"yfinance daily data does not cover weekly bar on {bar.bar_date.isoformat()}"
            )
        retimed.append(replace(bar, bar_date=last_daily))

    return sorted(retimed, key=lambda item: item.bar_date)


def _optional_string(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _optional_float(value: object) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if pd.isna(number):
        return None
    return number
