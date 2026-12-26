"""Portfolio services: accounts, ledger transactions, manual assets, FX and overview."""

from __future__ import annotations

import hashlib
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.time import utc_now_naive
from app.db.models import (
    FxRate,
    Instrument,
    ManualAsset,
    ManualAssetValuation,
    OHLCVBar,
    PortfolioAccount,
    PortfolioTransaction,
)
from app.portfolio_constants import (
    ACCOUNT_TYPES,
    DECIMAL_SCALE,
    FX_PROVIDER_PAIRS,
    FX_SCALE,
    MANUAL_ASSET_TYPES,
    PORTFOLIO_STALE_AFTER_DAYS,
    SUPPORTED_CURRENCIES,
    TRANSACTION_TYPES,
)
from app.providers.base import MarketDataProvider, MarketDataProviderError
from app.services.portfolio_calculator import (
    ZERO,
    AssetKey,
    AssetMeta,
    AssetQuote,
    FxTable,
    InsufficientPositionError,
    InvalidLedgerEntryError,
    LedgerAccount,
    LedgerTransaction,
    build_portfolio_view,
    calculate_ledger,
    quantize_output,
)
from app.timeframes import bar_is_complete


class PortfolioError(Exception):
    """Base error for portfolio operations."""


class PortfolioNotFoundError(PortfolioError, LookupError):
    """Raised when an account, asset, valuation or transaction is missing."""


class PortfolioConflictError(PortfolioError, ValueError):
    """Raised on duplicates or operations that violate existing ledger state."""


class PortfolioValidationError(PortfolioError, ValueError):
    """Raised when input fails business validation."""


@dataclass(frozen=True, slots=True)
class TransactionInput:
    account_id: int
    transaction_type: str
    executed_at: datetime
    quantity: Decimal
    unit_price: Decimal
    currency: str
    fee: Decimal = Decimal("0")
    fx_rate: Decimal | None = None
    instrument_id: int | None = None
    manual_asset_id: int | None = None
    transfer_account_id: int | None = None
    note: str | None = None


@dataclass(frozen=True, slots=True)
class FxRefreshItem:
    base_currency: str
    quote_currency: str
    provider_symbol: str
    success: bool
    rate: Decimal | None = None
    as_of_date: date | None = None
    source: str | None = None
    error: str | None = None


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _normalize_currency(value: str) -> str:
    code = value.strip().upper()
    if code not in SUPPORTED_CURRENCIES:
        supported = ", ".join(SUPPORTED_CURRENCIES)
        raise PortfolioValidationError(
            f"Desteklenmeyen para birimi {value!r}. Desteklenenler: {supported}."
        )
    return code


def _check_scale(value: Decimal, scale: int, label: str) -> None:
    quantum = Decimal(10) ** -scale
    if value != value.quantize(quantum, rounding=ROUND_HALF_UP):
        raise PortfolioValidationError(f"{label} en fazla {scale} ondalık basamak içerebilir.")


def _canonical_decimal(value: Decimal) -> str:
    normalized = value.normalize()
    if normalized == ZERO:
        return "0"
    return format(normalized, "f")


def _naive_utc(value: datetime) -> datetime:
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _compute_fingerprint(
    *,
    account_id: int,
    transaction_type: str,
    executed_at: datetime,
    quantity: Decimal,
    unit_price: Decimal,
    fee: Decimal,
    currency: str,
    fx_rate: Decimal,
    instrument_id: int | None,
    manual_asset_id: int | None,
    transfer_account_id: int | None,
) -> str:
    parts = [
        str(account_id),
        transaction_type,
        executed_at.isoformat(timespec="microseconds"),
        _canonical_decimal(quantity),
        _canonical_decimal(unit_price),
        _canonical_decimal(fee),
        currency,
        _canonical_decimal(fx_rate),
        str(instrument_id) if instrument_id is not None else "-",
        str(manual_asset_id) if manual_asset_id is not None else "-",
        str(transfer_account_id) if transfer_account_id is not None else "-",
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------


def list_accounts(session: Session) -> list[PortfolioAccount]:
    return list(session.scalars(select(PortfolioAccount).order_by(PortfolioAccount.id)).all())


def get_account(session: Session, account_id: int) -> PortfolioAccount:
    account = session.get(PortfolioAccount, account_id)
    if account is None:
        raise PortfolioNotFoundError(f"Hesap bulunamadı: {account_id}")
    return account


def create_account(
    session: Session,
    *,
    name: str,
    currency: str,
    broker: str | None = None,
    account_type: str = "manual",
    note: str | None = None,
) -> PortfolioAccount:
    cleaned_name = name.strip()
    if not cleaned_name:
        raise PortfolioValidationError("Hesap adı boş olamaz.")
    if len(cleaned_name) > 120:
        raise PortfolioValidationError("Hesap adı en fazla 120 karakter olabilir.")
    normalized_currency = _normalize_currency(currency)
    if account_type not in ACCOUNT_TYPES:
        raise PortfolioValidationError(
            f"Geçersiz hesap türü {account_type!r}. Geçerli türler: {', '.join(ACCOUNT_TYPES)}."
        )
    duplicate = session.scalar(
        select(PortfolioAccount).where(func.lower(PortfolioAccount.name) == cleaned_name.lower())
    )
    if duplicate is not None:
        raise PortfolioConflictError(f"Bu adla bir hesap zaten var: {cleaned_name}")

    account = PortfolioAccount(
        name=cleaned_name,
        broker=_clean_text(broker),
        currency=normalized_currency,
        account_type=account_type,
        note=_clean_text(note),
    )
    session.add(account)
    session.flush()
    return account


def update_account(
    session: Session,
    account_id: int,
    updates: Mapping[str, Any],
) -> PortfolioAccount:
    account = get_account(session, account_id)
    if "name" in updates and updates["name"] is not None:
        cleaned_name = str(updates["name"]).strip()
        if not cleaned_name:
            raise PortfolioValidationError("Hesap adı boş olamaz.")
        duplicate = session.scalar(
            select(PortfolioAccount).where(
                func.lower(PortfolioAccount.name) == cleaned_name.lower(),
                PortfolioAccount.id != account_id,
            )
        )
        if duplicate is not None:
            raise PortfolioConflictError(f"Bu adla bir hesap zaten var: {cleaned_name}")
        account.name = cleaned_name
    if "broker" in updates:
        account.broker = _clean_text(updates["broker"])
    if "note" in updates:
        account.note = _clean_text(updates["note"])
    if "account_type" in updates and updates["account_type"] is not None:
        if updates["account_type"] not in ACCOUNT_TYPES:
            raise PortfolioValidationError(f"Geçersiz hesap türü: {updates['account_type']!r}")
        account.account_type = str(updates["account_type"])
    if "is_active" in updates and updates["is_active"] is not None:
        account.is_active = bool(updates["is_active"])
    if "currency" in updates and updates["currency"] is not None:
        normalized_currency = _normalize_currency(str(updates["currency"]))
        if normalized_currency != account.currency:
            reference_count = session.scalar(
                select(func.count())
                .select_from(PortfolioTransaction)
                .where(
                    (PortfolioTransaction.account_id == account_id)
                    | (PortfolioTransaction.transfer_account_id == account_id)
                )
            )
            if reference_count:
                raise PortfolioConflictError("İşlemleri olan hesabın para birimi değiştirilemez.")
            account.currency = normalized_currency
    account.updated_at = utc_now_naive()
    session.flush()
    return account


def delete_account(session: Session, account_id: int) -> None:
    account = get_account(session, account_id)
    reference_count = session.scalar(
        select(func.count())
        .select_from(PortfolioTransaction)
        .where(
            (PortfolioTransaction.account_id == account_id)
            | (PortfolioTransaction.transfer_account_id == account_id)
        )
    )
    if reference_count:
        raise PortfolioConflictError(
            "İşlemleri bulunan hesap silinemez. Hesabı pasife alabilirsiniz."
        )
    session.delete(account)
    session.flush()


# ---------------------------------------------------------------------------
# Manual assets and append-only valuations
# ---------------------------------------------------------------------------


def list_manual_assets(session: Session) -> list[ManualAsset]:
    return list(session.scalars(select(ManualAsset).order_by(ManualAsset.symbol)).all())


def get_manual_asset(session: Session, manual_asset_id: int) -> ManualAsset:
    asset = session.get(ManualAsset, manual_asset_id)
    if asset is None:
        raise PortfolioNotFoundError(f"Manuel varlık bulunamadı: {manual_asset_id}")
    return asset


def latest_valuations_by_asset(
    session: Session,
) -> dict[int, ManualAssetValuation]:
    rows = session.scalars(
        select(ManualAssetValuation).order_by(
            ManualAssetValuation.manual_asset_id,
            ManualAssetValuation.valuation_date.desc(),
            ManualAssetValuation.id.desc(),
        )
    ).all()
    latest: dict[int, ManualAssetValuation] = {}
    for row in rows:
        latest.setdefault(row.manual_asset_id, row)
    return latest


def create_manual_asset(
    session: Session,
    *,
    symbol: str,
    name: str,
    asset_type: str,
    currency: str,
    unit: str = "adet",
    note: str | None = None,
) -> ManualAsset:
    normalized_symbol = symbol.strip().upper()
    if not normalized_symbol:
        raise PortfolioValidationError("Varlık sembolü boş olamaz.")
    if len(normalized_symbol) > 32:
        raise PortfolioValidationError("Varlık sembolü en fazla 32 karakter olabilir.")
    cleaned_name = name.strip()
    if not cleaned_name:
        raise PortfolioValidationError("Varlık adı boş olamaz.")
    if asset_type not in MANUAL_ASSET_TYPES:
        raise PortfolioValidationError(
            f"Geçersiz manuel varlık türü {asset_type!r}. Geçerli türler: "
            + ", ".join(MANUAL_ASSET_TYPES)
        )
    normalized_currency = _normalize_currency(currency)
    cleaned_unit = unit.strip() or "adet"
    duplicate = session.scalar(
        select(ManualAsset).where(func.lower(ManualAsset.symbol) == normalized_symbol.lower())
    )
    if duplicate is not None:
        raise PortfolioConflictError(f"Bu sembolle manuel varlık zaten var: {normalized_symbol}")

    asset = ManualAsset(
        symbol=normalized_symbol,
        name=cleaned_name,
        asset_type=asset_type,
        currency=normalized_currency,
        unit=cleaned_unit,
        note=_clean_text(note),
    )
    session.add(asset)
    session.flush()
    return asset


def update_manual_asset(
    session: Session,
    manual_asset_id: int,
    updates: Mapping[str, Any],
) -> ManualAsset:
    asset = get_manual_asset(session, manual_asset_id)
    if "symbol" in updates and updates["symbol"] is not None:
        normalized_symbol = str(updates["symbol"]).strip().upper()
        if not normalized_symbol:
            raise PortfolioValidationError("Varlık sembolü boş olamaz.")
        duplicate = session.scalar(
            select(ManualAsset).where(
                func.lower(ManualAsset.symbol) == normalized_symbol.lower(),
                ManualAsset.id != manual_asset_id,
            )
        )
        if duplicate is not None:
            raise PortfolioConflictError(
                f"Bu sembolle manuel varlık zaten var: {normalized_symbol}"
            )
        asset.symbol = normalized_symbol
    if "name" in updates and updates["name"] is not None:
        cleaned_name = str(updates["name"]).strip()
        if not cleaned_name:
            raise PortfolioValidationError("Varlık adı boş olamaz.")
        asset.name = cleaned_name
    if "asset_type" in updates and updates["asset_type"] is not None:
        if updates["asset_type"] not in MANUAL_ASSET_TYPES:
            raise PortfolioValidationError(
                f"Geçersiz manuel varlık türü: {updates['asset_type']!r}"
            )
        asset.asset_type = str(updates["asset_type"])
    if "unit" in updates and updates["unit"] is not None:
        asset.unit = str(updates["unit"]).strip() or "adet"
    if "note" in updates:
        asset.note = _clean_text(updates["note"])
    if "is_active" in updates and updates["is_active"] is not None:
        asset.is_active = bool(updates["is_active"])
    if "currency" in updates and updates["currency"] is not None:
        normalized_currency = _normalize_currency(str(updates["currency"]))
        if normalized_currency != asset.currency:
            has_transactions = session.scalar(
                select(func.count())
                .select_from(PortfolioTransaction)
                .where(PortfolioTransaction.manual_asset_id == manual_asset_id)
            )
            has_valuations = session.scalar(
                select(func.count())
                .select_from(ManualAssetValuation)
                .where(ManualAssetValuation.manual_asset_id == manual_asset_id)
            )
            if has_transactions or has_valuations:
                raise PortfolioConflictError(
                    "İşlemi veya değerlemesi olan manuel varlığın para birimi değiştirilemez."
                )
            asset.currency = normalized_currency
    asset.updated_at = utc_now_naive()
    session.flush()
    return asset


def delete_manual_asset(session: Session, manual_asset_id: int) -> None:
    asset = get_manual_asset(session, manual_asset_id)
    has_transactions = session.scalar(
        select(func.count())
        .select_from(PortfolioTransaction)
        .where(PortfolioTransaction.manual_asset_id == manual_asset_id)
    )
    has_valuations = session.scalar(
        select(func.count())
        .select_from(ManualAssetValuation)
        .where(ManualAssetValuation.manual_asset_id == manual_asset_id)
    )
    if has_transactions or has_valuations:
        raise PortfolioConflictError(
            "İşlemi veya değerleme geçmişi olan manuel varlık silinemez. Pasife alabilirsiniz."
        )
    session.delete(asset)
    session.flush()


def list_valuations(session: Session, manual_asset_id: int) -> list[ManualAssetValuation]:
    get_manual_asset(session, manual_asset_id)
    return list(
        session.scalars(
            select(ManualAssetValuation)
            .where(ManualAssetValuation.manual_asset_id == manual_asset_id)
            .order_by(
                ManualAssetValuation.valuation_date.desc(),
                ManualAssetValuation.id.desc(),
            )
        ).all()
    )


def create_manual_valuation(
    session: Session,
    manual_asset_id: int,
    *,
    valuation_date: date,
    unit_price: Decimal,
    note: str | None = None,
) -> ManualAssetValuation:
    get_manual_asset(session, manual_asset_id)
    if unit_price <= ZERO:
        raise PortfolioValidationError("Birim fiyat sıfır veya negatif olamaz.")
    _check_scale(unit_price, DECIMAL_SCALE, "Birim fiyat")
    existing = session.scalar(
        select(ManualAssetValuation).where(
            ManualAssetValuation.manual_asset_id == manual_asset_id,
            ManualAssetValuation.valuation_date == valuation_date,
        )
    )
    if existing is not None:
        raise PortfolioConflictError(
            "Bu varlık için aynı tarihte değerleme zaten kayıtlı; eski değerlemeler "
            "üzerine yazılmaz. Yeni bir tarih seçin."
        )
    valuation = ManualAssetValuation(
        manual_asset_id=manual_asset_id,
        valuation_date=valuation_date,
        unit_price=unit_price,
        source="manual",
        note=_clean_text(note),
    )
    session.add(valuation)
    session.flush()
    return valuation


# ---------------------------------------------------------------------------
# FX rates
# ---------------------------------------------------------------------------


def current_fx_rates(session: Session) -> list[FxRate]:
    rows = session.scalars(
        select(FxRate).order_by(
            FxRate.base_currency,
            FxRate.quote_currency,
            FxRate.as_of_date.desc(),
            FxRate.id.desc(),
        )
    ).all()
    latest: dict[tuple[str, str], FxRate] = {}
    for row in rows:
        latest.setdefault((row.base_currency, row.quote_currency), row)
    return sorted(latest.values(), key=lambda row: (row.base_currency, row.quote_currency))


def load_fx_table(session: Session) -> FxTable:
    rows = session.scalars(
        select(FxRate).order_by(
            FxRate.base_currency,
            FxRate.quote_currency,
            FxRate.as_of_date,
            FxRate.id,
        )
    ).all()
    latest: dict[tuple[str, str], FxRate] = {}
    historical: dict[tuple[str, str], list[tuple[date, Decimal]]] = {}
    for row in rows:
        pair = (row.base_currency, row.quote_currency)
        latest[pair] = row
        historical.setdefault(pair, []).append((row.as_of_date, row.rate))
    rates = {pair: row.rate for pair, row in latest.items()}
    return FxTable(rates, historical)


def upsert_fx_rate(
    session: Session,
    *,
    base_currency: str,
    quote_currency: str,
    rate: Decimal,
    as_of_date: date | None,
    source: str,
    note: str | None = None,
    fetched_at: datetime | None = None,
) -> tuple[FxRate, bool]:
    base = _normalize_currency(base_currency)
    quote = _normalize_currency(quote_currency)
    if base == quote:
        raise PortfolioValidationError("Kaynak ve hedef para birimi aynı olamaz.")
    if rate <= ZERO:
        raise PortfolioValidationError("Kur sıfır veya negatif olamaz.")
    _check_scale(rate, FX_SCALE, "Kur")
    effective_date = as_of_date or utc_now_naive().date()
    row = session.scalar(
        select(FxRate).where(
            FxRate.base_currency == base,
            FxRate.quote_currency == quote,
            FxRate.as_of_date == effective_date,
        )
    )
    now = fetched_at or utc_now_naive()
    if row is None:
        row = FxRate(
            base_currency=base,
            quote_currency=quote,
            rate=rate,
            as_of_date=effective_date,
            source=source,
            note=_clean_text(note),
            fetched_at=now,
        )
        session.add(row)
        session.flush()
        return row, True
    row.rate = rate
    row.source = source
    row.note = _clean_text(note)
    row.fetched_at = now
    session.flush()
    return row, False


def record_manual_fx_rate(
    session: Session,
    *,
    base_currency: str,
    quote_currency: str,
    rate: Decimal,
    as_of_date: date | None,
    note: str | None = None,
) -> tuple[FxRate, bool]:
    return upsert_fx_rate(
        session,
        base_currency=base_currency,
        quote_currency=quote_currency,
        rate=rate,
        as_of_date=as_of_date,
        source="manual",
        note=note,
    )


def refresh_fx_rates(session: Session, provider: MarketDataProvider) -> list[FxRefreshItem]:
    results: list[FxRefreshItem] = []
    for base, quote, provider_symbol in FX_PROVIDER_PAIRS:
        try:
            bars = provider.fetch_bars(provider_symbol, "1d")
        except MarketDataProviderError as exc:
            results.append(
                FxRefreshItem(
                    base_currency=base,
                    quote_currency=quote,
                    provider_symbol=provider_symbol,
                    success=False,
                    error=str(exc),
                )
            )
            continue
        except Exception as exc:  # noqa: BLE001 - isolate per-pair provider failures
            results.append(
                FxRefreshItem(
                    base_currency=base,
                    quote_currency=quote,
                    provider_symbol=provider_symbol,
                    success=False,
                    error=f"Kur sağlayıcısı beklenmeyen hata verdi: {exc}",
                )
            )
            continue

        if not bars:
            results.append(
                FxRefreshItem(
                    base_currency=base,
                    quote_currency=quote,
                    provider_symbol=provider_symbol,
                    success=False,
                    error="Sağlayıcı bu kur çifti için veri döndürmedi.",
                )
            )
            continue

        # Store the full daily history returned by the provider, not only the
        # latest close: transaction-date reporting cost needs an actual stored
        # rate on or before each trade date.  No rate is ever estimated.
        ordered_bars = sorted(
            bars,
            key=lambda bar: (bar.bar_date, bar.bar_timestamp or datetime.min),
        )
        rates_by_date: dict[date, Decimal] = {}
        invalid = False
        for bar in ordered_bars:
            if not math.isfinite(bar.close) or bar.close <= 0:
                invalid = True
                break
            rate = Decimal(str(bar.close)).quantize(
                Decimal(10) ** -FX_SCALE, rounding=ROUND_HALF_UP
            )
            if rate <= ZERO:
                invalid = True
                break
            rates_by_date[bar.bar_date] = rate
        if invalid or not rates_by_date:
            results.append(
                FxRefreshItem(
                    base_currency=base,
                    quote_currency=quote,
                    provider_symbol=provider_symbol,
                    success=False,
                    error="Sağlayıcı geçersiz kur değeri döndürdü.",
                )
            )
            continue

        fetched_at = utc_now_naive()
        latest_row: FxRate | None = None
        for bar_date in sorted(rates_by_date):
            latest_row, _ = upsert_fx_rate(
                session,
                base_currency=base,
                quote_currency=quote,
                rate=rates_by_date[bar_date],
                as_of_date=bar_date,
                source=provider.name,
                fetched_at=fetched_at,
            )
        assert latest_row is not None
        results.append(
            FxRefreshItem(
                base_currency=base,
                quote_currency=quote,
                provider_symbol=provider_symbol,
                success=True,
                rate=latest_row.rate,
                as_of_date=latest_row.as_of_date,
                source=latest_row.source,
            )
        )
    return results


# ---------------------------------------------------------------------------
# Ledger loading and transaction validation
# ---------------------------------------------------------------------------


def _load_instruments(session: Session) -> dict[int, Instrument]:
    return {instrument.id: instrument for instrument in session.scalars(select(Instrument)).all()}


def _load_manual_assets_map(session: Session) -> dict[int, ManualAsset]:
    return {asset.id: asset for asset in session.scalars(select(ManualAsset)).all()}


def _to_ledger_transaction(tx: PortfolioTransaction) -> LedgerTransaction:
    return LedgerTransaction(
        id=tx.id,
        account_id=tx.account_id,
        transaction_type=tx.transaction_type,
        executed_at=tx.executed_at,
        quantity=tx.quantity,
        unit_price=tx.unit_price,
        fee=tx.fee,
        currency=tx.currency,
        fx_rate=tx.fx_rate,
        instrument_id=tx.instrument_id,
        manual_asset_id=tx.manual_asset_id,
        transfer_account_id=tx.transfer_account_id,
    )


def _replay_ledger(
    session: Session,
    transactions: Sequence[LedgerTransaction],
    accounts: Mapping[int, PortfolioAccount],
    instruments: Mapping[int, Instrument],
    manual_assets: Mapping[int, ManualAsset],
) -> None:
    ledger_accounts = {
        account.id: LedgerAccount(id=account.id, currency=account.currency)
        for account in accounts.values()
    }
    asset_currencies: dict[AssetKey, str] = {}
    for instrument in instruments.values():
        asset_currencies[AssetKey("instrument", instrument.id)] = instrument.currency
    for asset in manual_assets.values():
        asset_currencies[AssetKey("manual_asset", asset.id)] = asset.currency
    try:
        calculate_ledger(ledger_accounts, transactions, asset_currencies)
    except InsufficientPositionError as exc:
        raise PortfolioValidationError(str(exc)) from exc
    except InvalidLedgerEntryError as exc:
        raise PortfolioValidationError(str(exc)) from exc


def _validate_transaction_payload(
    session: Session,
    payload: TransactionInput,
    *,
    existing_tx_id: int | None,
    allow_duplicate: bool,
) -> tuple[dict[str, Any], str]:
    """Validate candidate against DB state and the replayed ledger.

    Returns the normalized column values and the duplicate fingerprint.
    """
    tx_type = payload.transaction_type.strip().upper()
    if tx_type not in TRANSACTION_TYPES:
        raise PortfolioValidationError(f"Desteklenmeyen işlem türü: {payload.transaction_type!r}")

    accounts = {account.id: account for account in list_accounts(session)}
    account = accounts.get(payload.account_id)
    if account is None:
        raise PortfolioValidationError(f"Hesap bulunamadı: {payload.account_id}")

    executed_at = _naive_utc(payload.executed_at)
    quantity = payload.quantity
    unit_price = payload.unit_price
    fee = payload.fee
    currency = _normalize_currency(payload.currency)

    if quantity <= ZERO:
        raise PortfolioValidationError("İşlem miktarı sıfır veya negatif olamaz.")
    if unit_price <= ZERO:
        raise PortfolioValidationError("Birim fiyat sıfır veya negatif olamaz.")
    if fee < ZERO:
        raise PortfolioValidationError("Komisyon/ücret negatif olamaz.")
    _check_scale(quantity, DECIMAL_SCALE, "Miktar")
    _check_scale(unit_price, DECIMAL_SCALE, "Birim fiyat")
    _check_scale(fee, DECIMAL_SCALE, "Komisyon/ücret")

    instruments = _load_instruments(session)
    manual_assets = _load_manual_assets_map(session)

    instrument_id = payload.instrument_id
    manual_asset_id = payload.manual_asset_id
    transfer_account_id = payload.transfer_account_id

    if instrument_id is not None and manual_asset_id is not None:
        raise PortfolioValidationError(
            "İşlem aynı anda hem enstrüman hem manuel varlık referansı taşıyamaz."
        )

    asset_currency: str | None = None
    if instrument_id is not None:
        instrument = instruments.get(instrument_id)
        if instrument is None:
            raise PortfolioValidationError(f"Enstrüman bulunamadı: {instrument_id}")
        asset_currency = instrument.currency
    elif manual_asset_id is not None:
        manual_asset = manual_assets.get(manual_asset_id)
        if manual_asset is None:
            raise PortfolioValidationError(f"Manuel varlık bulunamadı: {manual_asset_id}")
        asset_currency = manual_asset.currency

    destination: PortfolioAccount | None = None
    if tx_type in ("BUY", "SELL"):
        if asset_currency is None:
            raise PortfolioValidationError("Alış/satış işlemleri bir varlık referansı gerektirir.")
        if transfer_account_id is not None:
            raise PortfolioValidationError("Varlık işlemleri transfer hesabı taşıyamaz.")
        if currency != asset_currency:
            raise PortfolioValidationError(
                f"İşlem para birimi varlığın para birimiyle aynı olmalıdır ({asset_currency})."
            )
    elif tx_type == "DIVIDEND":
        if transfer_account_id is not None:
            raise PortfolioValidationError("Temettü işlemi transfer hesabı taşıyamaz.")
        if unit_price != Decimal("1"):
            raise PortfolioValidationError("Temettü işlemlerinde birim fiyat 1 olmalıdır.")
        if asset_currency is not None and currency != asset_currency:
            raise PortfolioValidationError(
                "Temettü para birimi varlığın para birimiyle aynı olmalıdır."
            )
        if asset_currency is None and currency != account.currency:
            raise PortfolioValidationError(
                "Varlıksız temettü işlemi hesabın para biriminde olmalıdır."
            )
    elif tx_type in ("DEPOSIT", "WITHDRAWAL", "FEE"):
        if instrument_id is not None or manual_asset_id is not None:
            raise PortfolioValidationError("Nakit işlemleri varlık referansı taşıyamaz.")
        if transfer_account_id is not None:
            raise PortfolioValidationError("Nakit işlemleri transfer hesabı taşıyamaz.")
        if currency != account.currency:
            raise PortfolioValidationError(
                "Nakit işlem para birimi hesabın para birimiyle aynı olmalıdır "
                f"({account.currency})."
            )
        if unit_price != Decimal("1"):
            raise PortfolioValidationError("Nakit işlemlerinde birim fiyat 1 olmalıdır.")
        if fee != ZERO:
            raise PortfolioValidationError("Nakit işlemlerinde komisyon alanı 0 olmalıdır.")
    elif tx_type == "TRANSFER":
        if instrument_id is not None or manual_asset_id is not None:
            raise PortfolioValidationError("Transfer işlemi varlık referansı taşıyamaz.")
        if transfer_account_id is None:
            raise PortfolioValidationError("Transfer için hedef hesap belirtilmelidir.")
        destination = accounts.get(transfer_account_id)
        if destination is None:
            raise PortfolioValidationError(f"Hedef hesap bulunamadı: {transfer_account_id}")
        if destination.id == account.id:
            raise PortfolioValidationError("Transfer kaynak ve hedef hesap aynı olamaz.")
        if currency != account.currency:
            raise PortfolioValidationError(
                "Transfer para birimi kaynak hesabın para birimiyle aynı olmalıdır."
            )
        if unit_price != Decimal("1"):
            raise PortfolioValidationError("Transferde birim fiyat 1 olmalıdır.")
        if fee != ZERO:
            raise PortfolioValidationError("Transferde komisyon alanı 0 olmalıdır.")

    # FX rule: same-currency operations are exactly 1; cross-currency require
    # an explicit user-entered rate (never estimated).
    same_currency = (
        destination is None or destination.currency == account.currency
        if tx_type == "TRANSFER"
        else (asset_currency or account.currency) == account.currency
    )
    if payload.fx_rate is None:
        if not same_currency:
            raise PortfolioValidationError(
                "Farklı para birimli işlem için işlem anındaki döviz kuru zorunludur."
            )
        fx_rate = Decimal("1")
    else:
        fx_rate = payload.fx_rate
        if fx_rate <= ZERO:
            raise PortfolioValidationError("Döviz kuru sıfır veya negatif olamaz.")
        _check_scale(fx_rate, FX_SCALE, "Döviz kuru")
        if same_currency and fx_rate != Decimal("1"):
            raise PortfolioValidationError("Aynı para birimli işlemlerde döviz kuru 1 olmalıdır.")

    fingerprint = _compute_fingerprint(
        account_id=account.id,
        transaction_type=tx_type,
        executed_at=executed_at,
        quantity=quantity,
        unit_price=unit_price,
        fee=fee,
        currency=currency,
        fx_rate=fx_rate,
        instrument_id=instrument_id,
        manual_asset_id=manual_asset_id,
        transfer_account_id=transfer_account_id,
    )

    duplicate_query = select(PortfolioTransaction).where(
        PortfolioTransaction.fingerprint == fingerprint
    )
    if existing_tx_id is not None:
        duplicate_query = duplicate_query.where(PortfolioTransaction.id != existing_tx_id)
    duplicate = session.scalar(duplicate_query)
    if duplicate is not None and not allow_duplicate:
        raise PortfolioConflictError(
            "Aynı işlem zaten kayıtlı görünüyor (mükerrer işlem engellendi). "
            "Gerçekten aynı işlemse 'allow_duplicate' ile tekrar ekleyebilirsiniz."
        )

    existing_ledger = [
        _to_ledger_transaction(tx)
        for tx in session.scalars(select(PortfolioTransaction)).all()
        if tx.id != existing_tx_id
    ]
    candidate = LedgerTransaction(
        id=existing_tx_id,
        account_id=account.id,
        transaction_type=tx_type,
        executed_at=executed_at,
        quantity=quantity,
        unit_price=unit_price,
        fee=fee,
        currency=currency,
        fx_rate=fx_rate,
        instrument_id=instrument_id,
        manual_asset_id=manual_asset_id,
        transfer_account_id=transfer_account_id,
    )
    _replay_ledger(
        session,
        [*existing_ledger, candidate],
        accounts,
        instruments,
        manual_assets,
    )

    return (
        {
            "account_id": account.id,
            "transaction_type": tx_type,
            "executed_at": executed_at,
            "quantity": quantity,
            "unit_price": unit_price,
            "fee": fee,
            "currency": currency,
            "fx_rate": fx_rate,
            "instrument_id": instrument_id,
            "manual_asset_id": manual_asset_id,
            "transfer_account_id": transfer_account_id,
            "note": _clean_text(payload.note),
        },
        fingerprint,
    )


def create_transaction(
    session: Session,
    payload: TransactionInput,
    *,
    allow_duplicate: bool = False,
) -> PortfolioTransaction:
    values, fingerprint = _validate_transaction_payload(
        session, payload, existing_tx_id=None, allow_duplicate=allow_duplicate
    )
    transaction = PortfolioTransaction(fingerprint=fingerprint, **values)
    session.add(transaction)
    session.flush()
    return transaction


def get_transaction(session: Session, transaction_id: int) -> PortfolioTransaction:
    transaction = session.get(PortfolioTransaction, transaction_id)
    if transaction is None:
        raise PortfolioNotFoundError(f"İşlem bulunamadı: {transaction_id}")
    return transaction


def update_transaction(
    session: Session,
    transaction_id: int,
    payload: TransactionInput,
    *,
    allow_duplicate: bool = False,
) -> PortfolioTransaction:
    transaction = get_transaction(session, transaction_id)
    values, fingerprint = _validate_transaction_payload(
        session, payload, existing_tx_id=transaction_id, allow_duplicate=allow_duplicate
    )
    for column, value in values.items():
        setattr(transaction, column, value)
    transaction.fingerprint = fingerprint
    transaction.updated_at = utc_now_naive()
    session.flush()
    return transaction


def delete_transaction(session: Session, transaction_id: int) -> None:
    transaction = get_transaction(session, transaction_id)
    accounts = {account.id: account for account in list_accounts(session)}
    instruments = _load_instruments(session)
    manual_assets = _load_manual_assets_map(session)
    remaining = [
        _to_ledger_transaction(tx)
        for tx in session.scalars(select(PortfolioTransaction)).all()
        if tx.id != transaction_id
    ]
    try:
        _replay_ledger(session, remaining, accounts, instruments, manual_assets)
    except PortfolioValidationError as exc:
        raise PortfolioConflictError(
            "Bu işlem silinirse sonraki satış işlemleri geçersiz kalır: " + str(exc)
        ) from exc
    session.delete(transaction)
    session.flush()


def list_transactions(
    session: Session,
    *,
    account_id: int | None = None,
    transaction_type: str | None = None,
    limit: int = 500,
    offset: int = 0,
) -> list[PortfolioTransaction]:
    query = select(PortfolioTransaction)
    if account_id is not None:
        query = query.where(
            (PortfolioTransaction.account_id == account_id)
            | (PortfolioTransaction.transfer_account_id == account_id)
        )
    if transaction_type is not None:
        normalized = transaction_type.strip().upper()
        if normalized not in TRANSACTION_TYPES:
            raise PortfolioValidationError(f"Desteklenmeyen işlem türü: {transaction_type!r}")
        query = query.where(PortfolioTransaction.transaction_type == normalized)
    query = (
        query.options(
            selectinload(PortfolioTransaction.account),
            selectinload(PortfolioTransaction.transfer_account),
            selectinload(PortfolioTransaction.instrument),
            selectinload(PortfolioTransaction.manual_asset),
        )
        .order_by(
            PortfolioTransaction.executed_at.desc(),
            PortfolioTransaction.id.desc(),
        )
        .limit(limit)
        .offset(offset)
    )
    return list(session.scalars(query).all())


# ---------------------------------------------------------------------------
# Portfolio overview
# ---------------------------------------------------------------------------


def _latest_instrument_quotes(
    session: Session,
    instruments: Mapping[int, Instrument],
    now: datetime,
) -> dict[AssetKey, AssetQuote]:
    if not instruments:
        return {}
    instrument_ids = sorted(instruments)
    bars = session.scalars(
        select(OHLCVBar)
        .where(
            OHLCVBar.timeframe == "1d",
            OHLCVBar.instrument_id.in_(instrument_ids),
        )
        .order_by(
            OHLCVBar.instrument_id,
            OHLCVBar.bar_date.desc(),
            OHLCVBar.bar_timestamp.desc(),
        )
    ).all()

    quotes: dict[AssetKey, AssetQuote] = {}
    for bar in bars:
        key = AssetKey("instrument", bar.instrument_id)
        if key in quotes:
            continue
        instrument = instruments[bar.instrument_id]
        if not bar_is_complete(
            "1d",
            bar.bar_date,
            bar.bar_timestamp,
            timezone_name=instrument.timezone,
            now=now,
            exchange=instrument.exchange,
        ):
            continue
        price = Decimal(str(bar.close)).quantize(
            Decimal(10) ** -DECIMAL_SCALE, rounding=ROUND_HALF_UP
        )
        if price <= ZERO:
            continue
        quotes[key] = AssetQuote(
            price=price,
            price_date=bar.bar_date,
            source=bar.source_provider,
        )
    return quotes


def build_portfolio_overview(
    session: Session,
    display_currency: str,
    reporting_currency: str | None = None,
) -> dict[str, Any]:
    display = _normalize_currency(display_currency)
    reporting = (
        _normalize_currency(reporting_currency) if reporting_currency is not None else display
    )
    now = utc_now_naive()
    valuation_date = now.date()

    account_rows = list_accounts(session)
    accounts_by_id = {account.id: account for account in account_rows}
    ledger_accounts = {
        account.id: LedgerAccount(id=account.id, currency=account.currency)
        for account in account_rows
    }
    instruments = _load_instruments(session)
    manual_assets = _load_manual_assets_map(session)

    transaction_rows = list(session.scalars(select(PortfolioTransaction)).all())
    ledger_transactions = [_to_ledger_transaction(tx) for tx in transaction_rows]
    asset_currencies: dict[AssetKey, str] = {}
    for instrument in instruments.values():
        asset_currencies[AssetKey("instrument", instrument.id)] = instrument.currency
    for asset in manual_assets.values():
        asset_currencies[AssetKey("manual_asset", asset.id)] = asset.currency

    fx_table = load_fx_table(session)
    ledger_result = calculate_ledger(
        ledger_accounts,
        ledger_transactions,
        asset_currencies,
        reporting_currency=reporting,
        reporting_fx=fx_table,
    )

    asset_meta: dict[AssetKey, AssetMeta] = {}
    for instrument in instruments.values():
        asset_meta[AssetKey("instrument", instrument.id)] = AssetMeta(
            key=AssetKey("instrument", instrument.id),
            symbol=instrument.symbol,
            name=instrument.name,
            asset_kind="instrument",
            currency=instrument.currency,
            detail=instrument.exchange,
        )
    for asset in manual_assets.values():
        asset_meta[AssetKey("manual_asset", asset.id)] = AssetMeta(
            key=AssetKey("manual_asset", asset.id),
            symbol=asset.symbol,
            name=asset.name,
            asset_kind="manual_asset",
            currency=asset.currency,
            detail=asset.asset_type,
        )

    quotes = _latest_instrument_quotes(session, instruments, now)
    latest_valuations = latest_valuations_by_asset(session)
    for asset_id, valuation in latest_valuations.items():
        quotes[AssetKey("manual_asset", asset_id)] = AssetQuote(
            price=valuation.unit_price,
            price_date=valuation.valuation_date,
            source=valuation.source,
        )

    rate_rows = current_fx_rates(session)
    fx_rows_by_pair = {(row.base_currency, row.quote_currency): row for row in rate_rows}
    fx_as_of_dates = {pair: row.as_of_date for pair, row in fx_rows_by_pair.items()}
    used_stored_pairs: set[tuple[str, str]] = set()

    def _mark_used_conversion(base_currency: str, quote_currency: str) -> None:
        if base_currency == quote_currency:
            return
        _, pairs = fx_table.resolve(base_currency, quote_currency)
        used_stored_pairs.update(pairs)

    for state in ledger_result.asset_states.values():
        if state.quantity <= ZERO:
            continue
        asset_ccy = asset_currencies[state.asset]
        account = ledger_result.accounts[state.account_id]
        quote = quotes.get(state.asset)
        if quote is not None and quote.price is not None:
            _mark_used_conversion(asset_ccy, reporting)
            _mark_used_conversion(asset_ccy, account.currency)
    for account in ledger_result.accounts.values():
        _mark_used_conversion(account.currency, reporting)
        _mark_used_conversion(account.currency, display)

    stale_fx_pairs: set[tuple[str, str]] = set()
    used_fx_rates: list[dict[str, Any]] = []
    for pair in sorted(used_stored_pairs):
        row = fx_rows_by_pair.get(pair)
        if row is None:
            continue
        age_days = (valuation_date - row.as_of_date).days
        stale = age_days > PORTFOLIO_STALE_AFTER_DAYS
        if stale:
            stale_fx_pairs.add(pair)
        used_fx_rates.append(
            {
                "base_currency": row.base_currency,
                "quote_currency": row.quote_currency,
                "rate": row.rate,
                "as_of_date": row.as_of_date,
                "source": row.source,
                "fetched_at": row.fetched_at,
                "age_days": age_days,
                "stale": stale,
            }
        )

    view = build_portfolio_view(
        ledger_result,
        display_currency=display,
        asset_meta=asset_meta,
        quotes=quotes,
        fx=fx_table,
        as_of_date=valuation_date,
        fx_as_of_dates=fx_as_of_dates,
        stale_fx_pairs=stale_fx_pairs,
    )

    account_views: list[dict[str, Any]] = []
    for account_view in view.accounts:
        account = accounts_by_id[account_view.account_id]
        account_views.append(
            {
                "account_id": account_view.account_id,
                "name": account.name,
                "broker": account.broker,
                "account_type": account.account_type,
                "currency": account_view.currency,
                "is_active": account.is_active,
                "note": account.note,
                "cash_balance": account_view.cash_balance,
                "cash_balance_display": account_view.cash_balance_display,
                "cash_balance_reporting": account_view.cash_balance_reporting,
                "fx_rate_to_display": account_view.fx_rate_to_display,
                "deposits": account_view.deposits,
                "withdrawals": account_view.withdrawals,
                "fees_total": account_view.fees_total,
                "dividends_net": account_view.dividends_net,
                "transfer_in": account_view.transfer_in,
                "transfer_out": account_view.transfer_out,
                "transaction_count": account_view.transaction_count,
                "warnings": account_view.warnings,
                "warning_details": [
                    {
                        "code": detail.code,
                        "base_currency": detail.base_currency,
                        "quote_currency": detail.quote_currency,
                        "required_date": detail.required_date,
                        "observed_date": detail.observed_date,
                        "context": detail.context,
                    }
                    for detail in account_view.warning_details
                ],
            }
        )

    position_views: list[dict[str, Any]] = []
    for position in view.positions:
        is_instrument = position.asset.kind == "instrument"
        position_views.append(
            {
                "asset_kind": position.asset_kind,
                "instrument_id": position.asset.id if is_instrument else None,
                "manual_asset_id": None if is_instrument else position.asset.id,
                "symbol": position.symbol,
                "name": position.name,
                "detail": position.detail,
                "currency": position.currency,
                "quantity": position.quantity,
                "total_bought_quantity": position.total_bought_quantity,
                "avg_cost": position.avg_cost,
                "cost_basis": position.cost_basis,
                "market_value": position.market_value,
                "unrealized_pnl": position.unrealized_pnl,
                "realized_pnl": position.realized_pnl,
                "dividends": position.dividends,
                "fees": position.fees,
                "current_price": position.current_price,
                "price_date": position.price_date,
                "price_source": position.price_source,
                "market_value_display": position.market_value_display,
                "cost_basis_display": position.cost_basis_display,
                "unrealized_pnl_display": position.unrealized_pnl_display,
                "price_effect_display": position.price_effect_display,
                "fx_effect_display": position.fx_effect_display,
                "realized_pnl_display": position.realized_pnl_display,
                "dividends_display": position.dividends_display,
                "fees_display": position.fees_display,
                "market_value_reporting": position.market_value_reporting,
                "cost_basis_reporting": position.cost_basis_reporting,
                "unrealized_pnl_reporting": position.unrealized_pnl_reporting,
                "price_effect_reporting": position.price_effect_reporting,
                "fx_effect_reporting": position.fx_effect_reporting,
                "return_pct_reporting": position.return_pct_reporting,
                "warnings": position.warnings,
                "warning_details": [
                    {
                        "code": detail.code,
                        "base_currency": detail.base_currency,
                        "quote_currency": detail.quote_currency,
                        "required_date": detail.required_date,
                        "observed_date": detail.observed_date,
                        "context": detail.context,
                    }
                    for detail in position.warning_details
                ],
            }
        )

    summary = view.summary

    cash_balances_map: dict[str, dict[str, Any]] = {}
    for account_view in view.accounts:
        entry = cash_balances_map.setdefault(
            account_view.currency,
            {
                "currency": account_view.currency,
                "cash_balance": ZERO,
                "cash_balance_reporting": ZERO,
                "conversion_ok": True,
            },
        )
        entry["cash_balance"] += account_view.cash_balance
        if account_view.cash_balance_reporting is None:
            entry["conversion_ok"] = False
        elif entry["conversion_ok"]:
            entry["cash_balance_reporting"] += account_view.cash_balance_reporting
    cash_balances = [
        {
            "currency": currency,
            "cash_balance": quantize_output(entry["cash_balance"]),
            "cash_balance_reporting": (
                quantize_output(entry["cash_balance_reporting"]) if entry["conversion_ok"] else None
            ),
        }
        for currency, entry in sorted(cash_balances_map.items())
    ]

    return {
        "display_currency": display,
        "reporting_currency": reporting,
        "generated_at": now,
        "summary": {
            "display_currency": summary.display_currency,
            "reporting_currency": summary.reporting_currency,
            "total_value": summary.total_value,
            "total_positions_value": summary.total_positions_value,
            "total_cash_value": summary.total_cash_value,
            "total_cost_basis": summary.total_cost_basis,
            "unrealized_pnl": summary.unrealized_pnl,
            "unrealized_price_effect": summary.unrealized_price_effect,
            "unrealized_fx_effect": summary.unrealized_fx_effect,
            "realized_pnl": summary.realized_pnl,
            "realized_price_effect": summary.realized_price_effect,
            "realized_fx_effect": summary.realized_fx_effect,
            "dividend_income": summary.dividend_income,
            "fees": summary.fees,
            "total_value_reporting": summary.total_value_reporting,
            "total_positions_value_reporting": summary.total_positions_value_reporting,
            "total_cash_value_reporting": summary.total_cash_value_reporting,
            "total_cost_basis_reporting": summary.total_cost_basis_reporting,
            "unrealized_pnl_reporting": summary.unrealized_pnl_reporting,
            "unrealized_price_effect_reporting": summary.unrealized_price_effect_reporting,
            "unrealized_fx_effect_reporting": summary.unrealized_fx_effect_reporting,
            "realized_pnl_reporting": summary.realized_pnl_reporting,
            "realized_price_effect_reporting": summary.realized_price_effect_reporting,
            "realized_fx_effect_reporting": summary.realized_fx_effect_reporting,
            "return_pct_reporting": summary.return_pct_reporting,
            "missing_historical_fx_count": summary.missing_historical_fx_count,
            "missing_current_fx_count": summary.missing_current_fx_count,
            "stale_price_count": summary.stale_price_count,
            "stale_fx_pair_count": summary.stale_fx_pair_count,
            "used_fx_rates": used_fx_rates,
            "cash_balances": cash_balances,
            "position_count": summary.position_count,
            "account_count": summary.account_count,
            "missing_price_count": summary.missing_price_count,
            "missing_fx_count": summary.missing_fx_count,
            "warnings": summary.warnings,
            "warning_details": [
                {
                    "code": detail.code,
                    "base_currency": detail.base_currency,
                    "quote_currency": detail.quote_currency,
                    "required_date": detail.required_date,
                    "observed_date": detail.observed_date,
                    "context": detail.context,
                }
                for detail in summary.warning_details
            ],
        },
        "accounts": account_views,
        "positions": position_views,
        "allocation_by_asset": [
            {
                "kind": entry.kind,
                "label": entry.label,
                "symbol": entry.symbol,
                "currency": entry.currency,
                "value": entry.value,
                "percentage": entry.percentage,
            }
            for entry in view.allocation_by_asset
        ],
        "allocation_by_currency": [
            {
                "kind": entry.kind,
                "label": entry.label,
                "symbol": entry.symbol,
                "currency": entry.currency,
                "value": entry.value,
                "percentage": entry.percentage,
            }
            for entry in view.allocation_by_currency
        ],
        "fx_rates": [
            {
                "base_currency": row.base_currency,
                "quote_currency": row.quote_currency,
                "rate": row.rate,
                "as_of_date": row.as_of_date,
                "source": row.source,
                "fetched_at": row.fetched_at,
            }
            for row in rate_rows
        ],
    }
