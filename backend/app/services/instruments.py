"""Instrument seeding and provider-symbol verification."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.time import utc_now_naive
from app.db.models import Instrument, InstrumentProviderMapping
from app.providers.base import (
    MarketDataProvider,
    MarketDataProviderError,
    SymbolNotFoundError,
)
from app.services.normalization import BarNormalizationError, normalize_bars

PROVIDER_NAME = "yfinance"


@dataclass(frozen=True, slots=True)
class InitialInstrument:
    """Seed definition for one canonical instrument and candidate symbol."""

    symbol: str
    exchange: str
    currency: str
    asset_type: str
    name: str
    timezone: str
    provider_symbol: str


INITIAL_INSTRUMENTS: tuple[InitialInstrument, ...] = (
    InitialInstrument(
        "VWRA",
        "LSE",
        "USD",
        "etf",
        "Vanguard FTSE All-World UCITS ETF Acc",
        "Europe/London",
        "VWRA.L",
    ),
    InitialInstrument(
        "VUAA",
        "LSE",
        "USD",
        "etf",
        "Vanguard S&P 500 UCITS ETF Acc",
        "Europe/London",
        "VUAA.L",
    ),
    InitialInstrument(
        "SMH",
        "NASDAQ",
        "USD",
        "etf",
        "VanEck Semiconductor ETF",
        "America/New_York",
        "SMH",
    ),
    InitialInstrument(
        "VWCE",
        "XETRA",
        "EUR",
        "etf",
        "Vanguard FTSE All-World UCITS ETF Acc",
        "Europe/Berlin",
        "VWCE.DE",
    ),
    InitialInstrument(
        "CSPX",
        "LSE",
        "USD",
        "etf",
        "iShares Core S&P 500 UCITS ETF Acc",
        "Europe/London",
        "CSPX.L",
    ),
    InitialInstrument(
        "SPY",
        "NYSE Arca",
        "USD",
        "etf",
        "SPDR S&P 500 ETF Trust",
        "America/New_York",
        "SPY",
    ),
    InitialInstrument(
        "QQQ", "NASDAQ", "USD", "etf", "Invesco QQQ Trust", "America/New_York", "QQQ"
    ),
    InitialInstrument(
        "NVDA", "NASDAQ", "USD", "equity", "NVIDIA Corporation", "America/New_York", "NVDA"
    ),
    InitialInstrument("AAPL", "NASDAQ", "USD", "equity", "Apple Inc.", "America/New_York", "AAPL"),
    InitialInstrument(
        "MSFT",
        "NASDAQ",
        "USD",
        "equity",
        "Microsoft Corporation",
        "America/New_York",
        "MSFT",
    ),
    # M8.1: IBKR UCITS listings verified against FII ISINs (IE00BFZXGZ54,
    # IE00BYXVGX24, IE00BMC38736) and Yahoo metadata/close levels on 2026-12-21.
    # SMH (LSE) is the VanEck Semiconductor UCITS ETF, distinct from the
    # NASDAQ-listed SMH above; instruments are keyed by (symbol, exchange).
    InitialInstrument(
        "EQAC",
        "SWX",
        "USD",
        "etf",
        "Invesco EQQQ NASDAQ-100 UCITS ETF Acc",
        "Europe/Zurich",
        "EQAC.SW",
    ),
    InitialInstrument(
        "FUSD",
        "LSE",
        "USD",
        "etf",
        "Fidelity US Quality Income UCITS ETF Inc",
        "Europe/London",
        "FUSD.L",
    ),
    InitialInstrument(
        "SMH",
        "LSE",
        "USD",
        "etf",
        "VanEck Semiconductor UCITS ETF",
        "Europe/London",
        "SMH.L",
    ),
)

_EXCHANGE_ALIASES = {
    "NASDAQ": {"NASDAQ", "NMS", "NGM", "NCM", "NASDAQGS", "NASDAQGM", "NASDAQCM"},
    "NYSE": {"NYSE", "NYQ", "NYB"},
    "NYSEARCA": {"NYSEARCA", "PCX", "ARCA"},
    "XETRA": {"XETRA", "XETR", "GER", "DEUTSCHEBOERSE"},
    "LSE": {"LSE", "LONDON", "LONDONSTOCKEXCHANGE"},
    "SWX": {"SWX", "EBS", "SIX", "SIXSWISS", "SIXSWISSEXCHANGE"},
}


@dataclass(frozen=True, slots=True)
class SeedResult:
    """Counts of records created by an idempotent seed run."""

    instruments_created: int
    mappings_created: int


@dataclass(frozen=True, slots=True)
class VerificationResult:
    """Outcome of a provider-symbol verification attempt."""

    instrument_id: int
    provider_name: str
    provider_symbol: str
    is_verified: bool
    verified_at: datetime | None
    reason: str | None


class MappingNotFoundError(LookupError):
    """Raised when an instrument/provider mapping does not exist."""


def seed_initial_instruments(session: Session) -> SeedResult:
    """Insert missing initial instruments and unverified provider mappings."""
    instruments_created = 0
    mappings_created = 0

    for item in INITIAL_INSTRUMENTS:
        instrument = session.scalar(
            select(Instrument).where(
                Instrument.symbol == item.symbol,
                Instrument.exchange == item.exchange,
                Instrument.currency == item.currency,
            )
        )
        if instrument is None:
            instrument = Instrument(
                symbol=item.symbol,
                exchange=item.exchange,
                currency=item.currency,
                asset_type=item.asset_type,
                name=item.name,
                timezone=item.timezone,
            )
            session.add(instrument)
            session.flush()
            instruments_created += 1

        mapping = session.scalar(
            select(InstrumentProviderMapping).where(
                InstrumentProviderMapping.instrument_id == instrument.id,
                InstrumentProviderMapping.provider_name == PROVIDER_NAME,
            )
        )
        if mapping is None:
            session.add(
                InstrumentProviderMapping(
                    instrument=instrument,
                    provider_name=PROVIDER_NAME,
                    provider_symbol=item.provider_symbol,
                    is_verified=False,
                )
            )
            mappings_created += 1
        elif not mapping.is_verified and mapping.provider_symbol != item.provider_symbol:
            # Correct stale unverified candidates while leaving already
            # verified mappings untouched.
            mapping.provider_symbol = item.provider_symbol

    session.commit()
    return SeedResult(
        instruments_created=instruments_created,
        mappings_created=mappings_created,
    )


def verify_mapping(
    session: Session,
    instrument_id: int,
    provider_name: str,
    provider: MarketDataProvider,
    now: Callable[[], datetime] = utc_now_naive,
) -> VerificationResult:
    """Verify a provider mapping using provider metadata and a short data sample."""
    instrument = session.get(Instrument, instrument_id)
    if instrument is None:
        raise MappingNotFoundError(f"Instrument {instrument_id} not found")

    mapping = session.scalar(
        select(InstrumentProviderMapping).where(
            InstrumentProviderMapping.instrument_id == instrument_id,
            InstrumentProviderMapping.provider_name == provider_name,
        )
    )
    if mapping is None or provider.name != provider_name:
        raise MappingNotFoundError(
            f"Instrument {instrument_id} has no {provider_name} provider mapping"
        )
    if not instrument.is_active:
        return _result(
            instrument_id,
            mapping,
            verified=mapping.is_verified,
            reason="Instrument is inactive",
        )

    checked_at = now()
    try:
        metadata = provider.fetch_metadata(mapping.provider_symbol)
    except SymbolNotFoundError as exc:
        return _reject(
            session,
            instrument_id,
            mapping,
            f"provider does not recognize symbol: {exc}",
        )
    except MarketDataProviderError as exc:
        return _result(
            instrument_id,
            mapping,
            verified=mapping.is_verified,
            reason=f"Provider metadata check failed: {exc}",
        )

    reasons: list[str] = []
    if not metadata.currency:
        reasons.append("provider did not report a currency")
    elif _normalize(metadata.currency) != _normalize(instrument.currency):
        reasons.append(
            f"currency mismatch: expected {instrument.currency}, got {metadata.currency}"
        )

    if not (metadata.exchange or metadata.exchange_name):
        reasons.append("provider did not report an exchange")
    elif not _exchange_matches(instrument.exchange, metadata.exchange, metadata.exchange_name):
        reported = metadata.exchange_name or metadata.exchange
        reasons.append(f"exchange mismatch: expected {instrument.exchange}, got {reported}")

    if not metadata.name:
        reasons.append("provider did not report a name")
    elif not _name_matches(instrument.name, metadata.name):
        reasons.append(f"name mismatch: expected {instrument.name!r}, got {metadata.name!r}")

    if (
        metadata.timezone
        and instrument.timezone
        and _normalize(metadata.timezone) != _normalize(instrument.timezone)
    ):
        reasons.append(
            f"timezone mismatch: expected {instrument.timezone}, got {metadata.timezone}"
        )

    try:
        sample = provider.fetch_bars(
            mapping.provider_symbol,
            "1d",
            start=checked_at.date() - timedelta(days=14),
        )
    except SymbolNotFoundError as exc:
        return _reject(
            session,
            instrument_id,
            mapping,
            f"provider does not recognize symbol: {exc}",
        )
    except MarketDataProviderError as exc:
        return _result(
            instrument_id,
            mapping,
            verified=mapping.is_verified,
            reason=f"historical data sample failed: {exc}",
        )

    try:
        normalize_bars(sample)
    except BarNormalizationError as exc:
        reasons.append(f"historical data sample failed: {exc}")

    if reasons:
        return _reject(session, instrument_id, mapping, "; ".join(reasons))

    mapping.is_verified = True
    mapping.verified_at = checked_at
    session.commit()
    return _result(instrument_id, mapping, verified=True, reason=None)


def _result(
    instrument_id: int,
    mapping: InstrumentProviderMapping,
    *,
    verified: bool,
    reason: str | None,
) -> VerificationResult:
    return VerificationResult(
        instrument_id=instrument_id,
        provider_name=mapping.provider_name,
        provider_symbol=mapping.provider_symbol,
        is_verified=verified,
        verified_at=mapping.verified_at,
        reason=reason,
    )


def _reject(
    session: Session,
    instrument_id: int,
    mapping: InstrumentProviderMapping,
    reason: str,
) -> VerificationResult:
    """Persist a definitive verification failure and return the outcome."""
    mapping.is_verified = False
    mapping.verified_at = None
    session.commit()
    return _result(instrument_id, mapping, verified=False, reason=reason)


def _normalize(value: str) -> str:
    return "".join(character for character in value.upper() if character.isalnum())


def _exchange_matches(
    expected: str,
    exchange: str | None,
    exchange_name: str | None,
) -> bool:
    normalized_expected = _normalize(expected)
    aliases = _EXCHANGE_ALIASES.get(normalized_expected, {normalized_expected})
    reported = {_normalize(value) for value in (exchange, exchange_name) if value}
    return bool(aliases & reported)


def _name_matches(expected: str, reported: str) -> bool:
    """Require every meaningful expected product-name token to be present.

    Tokens match exactly or by prefix (so "Acc" matches "Accumulation") while
    conflicting share classes such as "Acc" vs "Distributing" are rejected.
    """
    expected_tokens = re.findall(r"[a-z0-9]+", expected.casefold())
    reported_tokens = re.findall(r"[a-z0-9]+", reported.casefold())
    if not expected_tokens or not reported_tokens:
        return False
    return all(
        any(_token_matches(token, candidate) for candidate in reported_tokens)
        for token in expected_tokens
    )


def _token_matches(expected: str, reported: str) -> bool:
    if expected == reported:
        return True
    if len(expected) >= 3 and len(reported) >= 3:
        return expected.startswith(reported) or reported.startswith(expected)
    return False
