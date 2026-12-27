"""Portfolio services: accounts, ledger transactions, manual assets, FX and overview."""

from __future__ import annotations

import hashlib
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.time import utc_now_naive
from app.db.models import (
    FxRate,
    ImportBatch,
    ImportSourceRow,
    Instrument,
    ManualAsset,
    ManualAssetValuation,
    OHLCVBar,
    PortfolioAccount,
    PortfolioTransaction,
)
from app.portfolio_constants import (
    ACCOUNT_TYPES,
    CRYPTO_ASSET_TYPE,
    CRYPTO_CURRENCY,
    CRYPTO_EXCHANGE,
    DECIMAL_SCALE,
    DUAL_ASSET_TRANSACTION_TYPES,
    EXTERNAL_TRANSFER_TYPES,
    FEE_ASSET_TRANSACTION_TYPES,
    FX_PROVIDER_PAIRS,
    FX_SCALE,
    LEGACY_EDITABLE_TRANSACTION_TYPES,
    MANUAL_ASSET_TYPES,
    PAIRED_TRANSFER_TYPES,
    PORTFOLIO_STALE_AFTER_DAYS,
    REWARD_VALUATION_METHODS,
    SETTLEMENT_CONVERSION_METHODS,
    SUPPORTED_CURRENCIES,
    TRANSACTION_TYPES,
    TRANSFER_SEMANTIC_TYPES,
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
    secondary_instrument_id: int | None = None
    secondary_manual_asset_id: int | None = None
    secondary_quantity: Decimal | None = None
    fee_instrument_id: int | None = None
    fee_manual_asset_id: int | None = None
    fee_quantity: Decimal | None = None
    total_value: Decimal | None = None
    valuation_method: str | None = None
    settlement_conversion_method: str | None = None
    fee_audit_json: list[dict[str, Any]] | None = None
    transfer_group_id: str | None = None
    note: str | None = None


_LEGACY_EDITABLE_TRANSACTION_FIELDS = frozenset(
    {
        "account_id",
        "transaction_type",
        "executed_at",
        "quantity",
        "unit_price",
        "fee",
        "currency",
        "fx_rate",
        "instrument_id",
        "manual_asset_id",
        "note",
    }
)
_NON_ACCOUNTING_TRANSACTION_FIELDS = frozenset({"id", "fingerprint", "created_at", "updated_at"})
# Any persisted or payload field outside the explicit legacy-editable set is
# treated as an advanced accounting field.  Building this from the ORM model
# and payload dataclass fails closed when new accounting columns are added.
_ADVANCED_TRANSACTION_FIELDS = tuple(
    sorted(
        (
            {column.name for column in PortfolioTransaction.__table__.columns}
            | {item.name for item in fields(TransactionInput)}
        )
        - _LEGACY_EDITABLE_TRANSACTION_FIELDS
        - _NON_ACCOUNTING_TRANSACTION_FIELDS
    )
)
_READ_ONLY_TRANSACTION_MESSAGE = (
    "Bu işlem salt okunurdur: genel düzenleme/silme yalnız BUY, SELL, DEPOSIT, "
    "WITHDRAWAL, FEE ve DIVIDEND türlerinde, gelişmiş muhasebe alanları boşken "
    "kullanılabilir. TRANSFER ve gelişmiş işlem kayıtları bu akıştan değiştirilemez "
    "veya silinemez."
)


@dataclass(frozen=True, slots=True)
class TransactionValidationContext:
    """Preloaded references and fingerprints for one bulk validation pass."""

    accounts: Mapping[int, PortfolioAccount]
    instruments: Mapping[int, Instrument]
    manual_assets: Mapping[int, ManualAsset]
    fingerprints: set[str] | frozenset[str]


_DUPLICATE_TRANSACTION_MESSAGE = (
    "Aynı işlem zaten kayıtlı görünüyor (mükerrer işlem engellendi). "
    "Gerçekten aynı işlemse 'allow_duplicate' ile tekrar ekleyebilirsiniz."
)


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


def _is_legacy_editable_transaction(transaction: PortfolioTransaction) -> bool:
    transaction_type = transaction.transaction_type.strip().upper()
    if transaction_type not in LEGACY_EDITABLE_TRANSACTION_TYPES:
        return False
    return all(getattr(transaction, field) is None for field in _ADVANCED_TRANSACTION_FIELDS)


def _is_legacy_editable_payload(payload: TransactionInput) -> bool:
    transaction_type = payload.transaction_type.strip().upper()
    if transaction_type not in LEGACY_EDITABLE_TRANSACTION_TYPES:
        return False
    return all(getattr(payload, field, None) is None for field in _ADVANCED_TRANSACTION_FIELDS)


def _require_legacy_editable_transaction(transaction: PortfolioTransaction) -> None:
    if not _is_legacy_editable_transaction(transaction):
        raise PortfolioConflictError(_READ_ONLY_TRANSACTION_MESSAGE)


def _require_legacy_editable_payload(payload: TransactionInput) -> None:
    if not _is_legacy_editable_payload(payload):
        raise PortfolioConflictError(
            _READ_ONLY_TRANSACTION_MESSAGE + " Yeni işlem verisi de bu kurala uygun değil."
        )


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
    secondary_instrument_id: int | None = None,
    secondary_manual_asset_id: int | None = None,
    secondary_quantity: Decimal | None = None,
    fee_instrument_id: int | None = None,
    fee_manual_asset_id: int | None = None,
    fee_quantity: Decimal | None = None,
    total_value: Decimal | None = None,
    valuation_method: str | None = None,
    transfer_group_id: str | None = None,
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
    # Keep legacy fingerprints byte-for-byte identical when none of the
    # Stage 2 dual-asset/audit fields are present.
    if any(
        value is not None
        for value in (
            secondary_instrument_id,
            secondary_manual_asset_id,
            secondary_quantity,
            fee_instrument_id,
            fee_manual_asset_id,
            fee_quantity,
            total_value,
            valuation_method,
            transfer_group_id,
        )
    ):
        parts.extend(
            [
                str(secondary_instrument_id) if secondary_instrument_id is not None else "-",
                str(secondary_manual_asset_id) if secondary_manual_asset_id is not None else "-",
                _canonical_decimal(secondary_quantity) if secondary_quantity is not None else "-",
                str(fee_instrument_id) if fee_instrument_id is not None else "-",
                str(fee_manual_asset_id) if fee_manual_asset_id is not None else "-",
                _canonical_decimal(fee_quantity) if fee_quantity is not None else "-",
                _canonical_decimal(total_value) if total_value is not None else "-",
                valuation_method or "-",
                transfer_group_id or "-",
            ]
        )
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
        secondary_instrument_id=tx.secondary_instrument_id,
        secondary_manual_asset_id=tx.secondary_manual_asset_id,
        secondary_quantity=tx.secondary_quantity,
        fee_instrument_id=tx.fee_instrument_id,
        fee_manual_asset_id=tx.fee_manual_asset_id,
        fee_quantity=tx.fee_quantity,
        total_value=tx.total_value,
        valuation_method=tx.valuation_method,
        settlement_conversion_method=tx.settlement_conversion_method,
        transfer_group_id=tx.transfer_group_id,
    )


def is_usdt_usd_peg_instrument(instrument: Instrument | None) -> bool:
    """Return True only for the canonical crypto USDT/USD instrument."""
    return bool(
        instrument is not None
        and instrument.asset_type == CRYPTO_ASSET_TYPE
        and instrument.exchange == CRYPTO_EXCHANGE
        and instrument.currency == CRYPTO_CURRENCY
        and instrument.symbol.upper() == "USDT"
    )


def usdt_peg_asset_keys(instruments: Mapping[int, Instrument]) -> frozenset[AssetKey]:
    return frozenset(
        AssetKey("instrument", instrument.id)
        for instrument in instruments.values()
        if is_usdt_usd_peg_instrument(instrument)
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
        calculate_ledger(
            ledger_accounts,
            transactions,
            asset_currencies,
            peg_assumption_asset_keys=usdt_peg_asset_keys(instruments),
        )
    except InsufficientPositionError as exc:
        raise PortfolioValidationError(str(exc)) from exc
    except InvalidLedgerEntryError as exc:
        raise PortfolioValidationError(str(exc)) from exc


def _ledger_candidate_from_values(
    values: Mapping[str, Any], tx_id: int | None
) -> LedgerTransaction:
    return LedgerTransaction(
        id=tx_id,
        account_id=values["account_id"],
        transaction_type=values["transaction_type"],
        executed_at=values["executed_at"],
        quantity=values["quantity"],
        unit_price=values["unit_price"],
        fee=values["fee"],
        currency=values["currency"],
        fx_rate=values["fx_rate"],
        instrument_id=values["instrument_id"],
        manual_asset_id=values["manual_asset_id"],
        transfer_account_id=values["transfer_account_id"],
        secondary_instrument_id=values["secondary_instrument_id"],
        secondary_manual_asset_id=values["secondary_manual_asset_id"],
        secondary_quantity=values["secondary_quantity"],
        fee_instrument_id=values["fee_instrument_id"],
        fee_manual_asset_id=values["fee_manual_asset_id"],
        fee_quantity=values["fee_quantity"],
        total_value=values["total_value"],
        valuation_method=values["valuation_method"],
        settlement_conversion_method=values.get("settlement_conversion_method"),
        transfer_group_id=values["transfer_group_id"],
    )


def _validate_transaction_payload(
    session: Session,
    payload: TransactionInput,
    *,
    existing_tx_id: int | None,
    allow_duplicate: bool,
    replay: bool = True,
    validation_context: TransactionValidationContext | None = None,
) -> tuple[dict[str, Any], str]:
    """Validate candidate against DB state and the replayed ledger.

    Returns the normalized column values and the duplicate fingerprint.
    """
    tx_type = payload.transaction_type.strip().upper()
    if tx_type not in TRANSACTION_TYPES:
        raise PortfolioValidationError(f"Desteklenmeyen işlem türü: {payload.transaction_type!r}")

    if validation_context is None:
        accounts = {account.id: account for account in list_accounts(session)}
    else:
        accounts = validation_context.accounts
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
    if tx_type in ("OPENING_BALANCE", "REWARD"):
        if unit_price < ZERO:
            raise PortfolioValidationError("Birim fiyat negatif olamaz.")
    elif unit_price <= ZERO:
        raise PortfolioValidationError("Birim fiyat sıfır veya negatif olamaz.")
    if fee < ZERO:
        raise PortfolioValidationError("Komisyon/ücret negatif olamaz.")
    _check_scale(quantity, DECIMAL_SCALE, "Miktar")
    _check_scale(unit_price, DECIMAL_SCALE, "Birim fiyat")
    _check_scale(fee, DECIMAL_SCALE, "Komisyon/ücret")

    if validation_context is None:
        instruments = _load_instruments(session)
        manual_assets = _load_manual_assets_map(session)
    else:
        instruments = validation_context.instruments
        manual_assets = validation_context.manual_assets

    instrument_id = payload.instrument_id
    manual_asset_id = payload.manual_asset_id
    transfer_account_id = payload.transfer_account_id

    if instrument_id is not None and manual_asset_id is not None:
        raise PortfolioValidationError(
            "İşlem aynı anda hem enstrüman hem manuel varlık referansı taşıyamaz."
        )

    def _resolve_asset_ref(
        ref_instrument_id: int | None,
        ref_manual_asset_id: int | None,
        *,
        label: str,
    ) -> str | None:
        if ref_instrument_id is not None and ref_manual_asset_id is not None:
            raise PortfolioValidationError(
                f"{label} aynı anda hem enstrüman hem manuel varlık referansı taşıyamaz."
            )
        if ref_instrument_id is not None:
            instrument = instruments.get(ref_instrument_id)
            if instrument is None:
                raise PortfolioValidationError(f"Enstrüman bulunamadı: {ref_instrument_id}")
            return instrument.currency
        if ref_manual_asset_id is not None:
            manual_asset = manual_assets.get(ref_manual_asset_id)
            if manual_asset is None:
                raise PortfolioValidationError(f"Manuel varlık bulunamadı: {ref_manual_asset_id}")
            return manual_asset.currency
        return None

    asset_currency = _resolve_asset_ref(instrument_id, manual_asset_id, label="İşlem")

    secondary_instrument_id = payload.secondary_instrument_id
    secondary_manual_asset_id = payload.secondary_manual_asset_id
    secondary_quantity = payload.secondary_quantity
    secondary_given = any(
        value is not None
        for value in (
            secondary_instrument_id,
            secondary_manual_asset_id,
            secondary_quantity,
        )
    )
    if tx_type not in DUAL_ASSET_TRANSACTION_TYPES:
        if secondary_given:
            raise PortfolioValidationError(
                "İkincil varlık alanları yalnız BUY/SELL/SWAP/SMALL_ASSET_EXCHANGE "
                "işlemlerinde kullanılabilir."
            )
        secondary_currency: str | None = None
    else:
        secondary_currency = _resolve_asset_ref(
            secondary_instrument_id,
            secondary_manual_asset_id,
            label="İkincil varlık",
        )
        if secondary_currency is None:
            if secondary_quantity is not None:
                raise PortfolioValidationError(
                    "İkincil varlık referansı olmadan ikincil miktar girilemez."
                )
            if tx_type == "SWAP":
                raise PortfolioValidationError(
                    "Takas birincil ve ikincil varlık birlikte gerektirir."
                )
            if tx_type == "SMALL_ASSET_EXCHANGE":
                raise PortfolioValidationError(
                    "Küçük varlık takası birincil ve ikincil (BNB) varlık birlikte gerektirir."
                )
        else:
            if secondary_quantity is None or secondary_quantity <= ZERO:
                raise PortfolioValidationError("İkincil varlık miktarı pozitif olmalıdır.")
            _check_scale(secondary_quantity, DECIMAL_SCALE, "İkincil varlık miktarı")
            if secondary_currency != currency:
                raise PortfolioValidationError(
                    "İkincil varlık para birimi işlem para birimiyle aynı olmalıdır."
                )
            if (
                secondary_instrument_id is not None and secondary_instrument_id == instrument_id
            ) or (
                secondary_manual_asset_id is not None
                and secondary_manual_asset_id == manual_asset_id
            ):
                raise PortfolioValidationError("İkincil varlık birincil varlıkla aynı olamaz.")

    settlement_conversion_method = payload.settlement_conversion_method
    if settlement_conversion_method is not None:
        settlement_conversion_method = settlement_conversion_method.strip().upper() or None
    secondary_is_usdt_peg = bool(
        secondary_instrument_id is not None
        and is_usdt_usd_peg_instrument(instruments.get(secondary_instrument_id))
    )
    if tx_type in {"BUY", "SELL"} and secondary_currency is not None:
        if secondary_is_usdt_peg:
            if settlement_conversion_method not in SETTLEMENT_CONVERSION_METHODS:
                raise PortfolioValidationError(
                    "USDT/USD ikincil varlıklı alış/satışta açık dönüşüm varsayımı gerekir. "
                    "Desteklenen yöntem: PEG_ASSUMPTION."
                )
        elif settlement_conversion_method is not None:
            raise PortfolioValidationError(
                "PEG_ASSUMPTION yalnızca USDT/USD ikincil enstrümanı için kullanılabilir; "
                "diğer coin veya manuel varlıklar bu varsayımı kullanamaz."
            )
    elif settlement_conversion_method is not None:
        raise PortfolioValidationError(
            "Dönüşüm varsayımı yalnız ikincil varlıklı BUY/SELL işlemlerinde kullanılabilir."
        )

    fee_instrument_id = payload.fee_instrument_id
    fee_manual_asset_id = payload.fee_manual_asset_id
    fee_quantity = payload.fee_quantity
    fee_asset_given = any(
        value is not None for value in (fee_instrument_id, fee_manual_asset_id, fee_quantity)
    )
    if tx_type not in FEE_ASSET_TRANSACTION_TYPES:
        if fee_asset_given:
            raise PortfolioValidationError(
                "Ücret varlığı alanları yalnız BUY/SELL/SWAP işlemlerinde kullanılabilir."
            )
    else:
        fee_currency = _resolve_asset_ref(
            fee_instrument_id, fee_manual_asset_id, label="Ücret varlığı"
        )
        if fee_currency is None:
            if fee_quantity is not None:
                raise PortfolioValidationError(
                    "Ücret varlığı referansı olmadan ücret miktarı girilemez."
                )
        else:
            if fee_quantity is None or fee_quantity <= ZERO:
                raise PortfolioValidationError("Ücret varlığı miktarı pozitif olmalıdır.")
            _check_scale(fee_quantity, DECIMAL_SCALE, "Ücret varlığı miktarı")
            if fee != ZERO:
                raise PortfolioValidationError("Farklı varlıkta ücret alanında fee 0 olmalıdır.")
            if fee_currency != currency:
                raise PortfolioValidationError(
                    "Ücret varlığı para birimi işlem para birimiyle aynı olmalıdır."
                )
            if (
                fee_instrument_id is not None
                and fee_instrument_id in (instrument_id, secondary_instrument_id)
            ) or (
                fee_manual_asset_id is not None
                and fee_manual_asset_id in (manual_asset_id, secondary_manual_asset_id)
            ):
                raise PortfolioValidationError("Ücret varlığı işlem varlıklarıyla aynı olamaz.")

    total_value = payload.total_value
    valuation_method = payload.valuation_method
    if valuation_method is not None:
        valuation_method = valuation_method.strip().lower() or None
    if tx_type == "OPENING_BALANCE":
        if fee != ZERO:
            raise PortfolioValidationError("Açılış/ödül işleminde ücret alanı 0 olmalıdır.")
        if valuation_method not in (None, "cost_basis"):
            raise PortfolioValidationError(
                "Açılış bakiyesi değerleme yöntemi cost_basis olmalıdır."
            )
        if total_value is not None:
            if total_value < ZERO:
                raise PortfolioValidationError("Toplam değer negatif olamaz.")
            _check_scale(total_value, DECIMAL_SCALE, "Toplam değer")
        elif valuation_method is not None:
            raise PortfolioValidationError(
                "Maliyet tabanı bilinmeyen açılış bakiyesinde değerleme yöntemi belirtilemez."
            )
    elif tx_type == "REWARD":
        if total_value is None:
            raise PortfolioValidationError("Ödül işlemi toplam değer (ödül değeri) gerektirir.")
        if total_value < ZERO:
            raise PortfolioValidationError("Toplam değer negatif olamaz.")
        _check_scale(total_value, DECIMAL_SCALE, "Toplam değer")
        if fee != ZERO:
            raise PortfolioValidationError("Açılış/ödül işleminde ücret alanı 0 olmalıdır.")
        if valuation_method not in REWARD_VALUATION_METHODS:
            raise PortfolioValidationError(
                "Ödül için doğrulanmış fiyat, manuel değer veya açık sıfır maliyet "
                "kararı gereklidir."
            )
        if valuation_method == "zero_cost":
            if total_value != ZERO:
                raise PortfolioValidationError("Sıfır maliyetli ödülde toplam değer 0 olmalıdır.")
        elif total_value <= ZERO:
            raise PortfolioValidationError("Değerlenmiş ödülde toplam değer pozitif olmalıdır.")
    elif tx_type == "EXTERNAL_TRANSFER_IN":
        if fee != ZERO:
            raise PortfolioValidationError("Dış transferde ücret alanı 0 olmalıdır.")
        if total_value is not None:
            if total_value < ZERO:
                raise PortfolioValidationError("Toplam değer negatif olamaz.")
            _check_scale(total_value, DECIMAL_SCALE, "Toplam değer")
            if valuation_method != "cost_basis":
                raise PortfolioValidationError(
                    "Dış transfer girişinde bilinen maliyet için cost_basis gereklidir."
                )
        elif valuation_method is not None:
            raise PortfolioValidationError(
                "Maliyet tabanı bilinmeyen dış transfer girişinde değerleme yöntemi belirtilemez."
            )
    elif tx_type in TRANSFER_SEMANTIC_TYPES:
        if fee != ZERO:
            raise PortfolioValidationError(
                "Transfer ve token migration işlemlerinde ücret alanı 0 olmalıdır."
            )
        if total_value is not None or valuation_method is not None:
            raise PortfolioValidationError(
                "Toplam değer/değerleme yöntemi transfer ve token migration işlemlerinde "
                "kullanılamaz."
            )
    elif tx_type == "SMALL_ASSET_EXCHANGE":
        if fee != ZERO:
            raise PortfolioValidationError("Küçük varlık takasında ücret alanı 0 olmalıdır.")
        if total_value is None:
            if valuation_method is not None:
                raise PortfolioValidationError(
                    "Değeri bilinmeyen küçük varlık takasında değerleme yöntemi belirtilemez."
                )
        else:
            if total_value <= ZERO:
                raise PortfolioValidationError(
                    "Değeri bilinen küçük varlık takasında toplam değer pozitif olmalıdır."
                )
            _check_scale(total_value, DECIMAL_SCALE, "Toplam değer")
            if valuation_method not in ("verified_price", "manual_value"):
                raise PortfolioValidationError(
                    "Küçük varlık takası için verified_price veya manual_value değerlemesi "
                    "gereklidir."
                )
    elif total_value is not None or valuation_method is not None:
        raise PortfolioValidationError(
            "Toplam değer/değerleme yöntemi yalnız OPENING_BALANCE, REWARD, "
            "SMALL_ASSET_EXCHANGE ve EXTERNAL_TRANSFER_IN içindir."
        )

    transfer_group_id = payload.transfer_group_id
    if tx_type in PAIRED_TRANSFER_TYPES:
        cleaned_group = _clean_text(transfer_group_id)
        if cleaned_group is None:
            raise PortfolioValidationError("Varlık transferi transfer_group_id gerektirir.")
        if len(cleaned_group) > 64:
            raise PortfolioValidationError("transfer_group_id en fazla 64 karakter olabilir.")
        transfer_group_id = cleaned_group
    else:
        if transfer_group_id is not None:
            raise PortfolioValidationError(
                "transfer_group_id yalnız iç transfer ve token migration işlemlerinde "
                "kullanılabilir."
            )
        transfer_group_id = None

    if tx_type in TRANSFER_SEMANTIC_TYPES and unit_price != Decimal("1"):
        raise PortfolioValidationError(
            "Transfer ve token migration işlemlerinde birim fiyat 1 olmalıdır."
        )
    if tx_type == "SMALL_ASSET_EXCHANGE" and unit_price != Decimal("1"):
        raise PortfolioValidationError("Küçük varlık takasında birim fiyat 1 olmalıdır.")

    destination: PortfolioAccount | None = None
    if tx_type in {
        "BUY",
        "SELL",
        "SWAP",
        "SMALL_ASSET_EXCHANGE",
        "OPENING_BALANCE",
        "REWARD",
        "ASSET_TRANSFER_IN",
        "ASSET_TRANSFER_OUT",
        "EXTERNAL_TRANSFER_IN",
        "EXTERNAL_TRANSFER_OUT",
        "TOKEN_MIGRATION_IN",
        "TOKEN_MIGRATION_OUT",
    }:
        if asset_currency is None:
            raise PortfolioValidationError(
                "Varlık gerektiren işlemler bir varlık referansı gerektirir."
            )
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
        secondary_instrument_id=secondary_instrument_id,
        secondary_manual_asset_id=secondary_manual_asset_id,
        secondary_quantity=secondary_quantity,
        fee_instrument_id=fee_instrument_id,
        fee_manual_asset_id=fee_manual_asset_id,
        fee_quantity=fee_quantity,
        total_value=total_value,
        valuation_method=valuation_method,
        transfer_group_id=transfer_group_id,
    )

    if validation_context is None:
        duplicate_query = select(PortfolioTransaction).where(
            PortfolioTransaction.fingerprint == fingerprint
        )
        if existing_tx_id is not None:
            duplicate_query = duplicate_query.where(PortfolioTransaction.id != existing_tx_id)
        duplicate_exists = session.scalar(duplicate_query) is not None
    else:
        duplicate_exists = fingerprint in validation_context.fingerprints
    if duplicate_exists and not allow_duplicate:
        raise PortfolioConflictError(_DUPLICATE_TRANSACTION_MESSAGE)

    values: dict[str, Any] = {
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
        "secondary_instrument_id": secondary_instrument_id,
        "secondary_manual_asset_id": secondary_manual_asset_id,
        "secondary_quantity": secondary_quantity,
        "fee_instrument_id": fee_instrument_id,
        "fee_manual_asset_id": fee_manual_asset_id,
        "fee_quantity": fee_quantity,
        "total_value": total_value,
        "valuation_method": valuation_method,
        "settlement_conversion_method": settlement_conversion_method,
        "fee_audit_json": payload.fee_audit_json or None,
        "transfer_group_id": transfer_group_id,
        "note": _clean_text(payload.note),
    }
    if replay:
        existing_ledger = [
            _to_ledger_transaction(tx)
            for tx in session.scalars(select(PortfolioTransaction)).all()
            if tx.id != existing_tx_id
        ]
        candidate = _ledger_candidate_from_values(values, existing_tx_id)
        _replay_ledger(
            session,
            [*existing_ledger, candidate],
            accounts,
            instruments,
            manual_assets,
        )
    return values, fingerprint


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


def _create_paired_transactions(
    session: Session,
    out_payload: TransactionInput,
    in_payload: TransactionInput,
    *,
    out_type: str,
    in_type: str,
    label: str,
) -> tuple[PortfolioTransaction, PortfolioTransaction]:
    actual_out = out_payload.transaction_type.strip().upper()
    actual_in = in_payload.transaction_type.strip().upper()
    if actual_out != out_type or actual_in != in_type:
        raise PortfolioValidationError(f"{label} çifti bir {out_type} ve bir {in_type} gerektirir.")
    out_values, out_fingerprint = _validate_transaction_payload(
        session,
        out_payload,
        existing_tx_id=None,
        allow_duplicate=False,
        replay=False,
    )
    in_values, in_fingerprint = _validate_transaction_payload(
        session,
        in_payload,
        existing_tx_id=None,
        allow_duplicate=False,
        replay=False,
    )
    if out_values["transfer_group_id"] != in_values["transfer_group_id"]:
        raise PortfolioValidationError(
            f"{label} çifti aynı transfer_group_id değerini taşımalıdır."
        )
    accounts = {account.id: account for account in list_accounts(session)}
    instruments = _load_instruments(session)
    manual_assets = _load_manual_assets_map(session)
    existing_ledger = [
        _to_ledger_transaction(tx) for tx in session.scalars(select(PortfolioTransaction)).all()
    ]
    out_candidate = _ledger_candidate_from_values(out_values, None)
    in_candidate = _ledger_candidate_from_values(in_values, None)
    _replay_ledger(
        session,
        [*existing_ledger, out_candidate, in_candidate],
        accounts,
        instruments,
        manual_assets,
    )
    out_transaction = PortfolioTransaction(fingerprint=out_fingerprint, **out_values)
    in_transaction = PortfolioTransaction(fingerprint=in_fingerprint, **in_values)
    session.add_all([out_transaction, in_transaction])
    session.flush()
    return out_transaction, in_transaction


def create_asset_transfer_pair(
    session: Session,
    out_payload: TransactionInput,
    in_payload: TransactionInput,
) -> tuple[PortfolioTransaction, PortfolioTransaction]:
    """Create an internal account-to-account ASSET_TRANSFER pair atomically."""
    return _create_paired_transactions(
        session,
        out_payload,
        in_payload,
        out_type="ASSET_TRANSFER_OUT",
        in_type="ASSET_TRANSFER_IN",
        label="Varlık transferi",
    )


def create_token_migration_pair(
    session: Session,
    out_payload: TransactionInput,
    in_payload: TransactionInput,
) -> tuple[PortfolioTransaction, PortfolioTransaction]:
    """Create a same-account TOKEN_MIGRATION pair atomically."""
    return _create_paired_transactions(
        session,
        out_payload,
        in_payload,
        out_type="TOKEN_MIGRATION_OUT",
        in_type="TOKEN_MIGRATION_IN",
        label="Token migration",
    )


def create_external_transfer(
    session: Session,
    payload: TransactionInput,
) -> PortfolioTransaction:
    """Create one one-sided external wallet movement."""
    if payload.transaction_type.strip().upper() not in EXTERNAL_TRANSFER_TYPES:
        raise PortfolioValidationError(
            "Dış transfer bir EXTERNAL_TRANSFER_IN veya EXTERNAL_TRANSFER_OUT gerektirir."
        )
    return create_transaction(session, payload, allow_duplicate=False)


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
    # Validate both the stored record and the proposed replacement before any
    # field is mutated, so advanced records cannot be overwritten or converted.
    _require_legacy_editable_transaction(transaction)
    _require_legacy_editable_payload(payload)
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
    _require_legacy_editable_transaction(transaction)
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


def _pending_binance_quantities(
    session: Session,
) -> tuple[dict[str, tuple[Decimal, int]], int]:
    """Return pending signed quantity deltas by coin without touching the ledger.

    Rows are deduplicated by semantic candidate key across batches; a pending
    row whose key was later imported is not counted as pending.  These values
    are display-only and are never fed into cost-basis or realized P&L logic.
    """
    rows = session.execute(
        select(ImportSourceRow, ImportBatch.broker)
        .join(ImportBatch, ImportBatch.id == ImportSourceRow.batch_id)
        .where(ImportBatch.broker == "BINANCE")
    ).all()
    imported_keys = {
        row.source_event_candidate_key
        for row, _broker in rows
        if row.action == "imported" and row.source_event_candidate_key
    }
    pending_by_key: dict[str, ImportSourceRow] = {}
    for row, _broker in rows:
        if row.action != "pending":
            continue
        key = row.source_event_candidate_key or f"source-row:{row.id}"
        if key in imported_keys:
            continue
        pending_by_key.setdefault(key, row)
    by_coin: dict[str, tuple[Decimal, int]] = {}
    for row in pending_by_key.values():
        if not row.coin or row.change_text is None:
            continue
        try:
            change = Decimal(row.change_text)
        except Exception:  # noqa: BLE001 - malformed legacy audit row is ignored for display
            continue
        coin = row.coin.upper()
        current_qty, current_count = by_coin.get(coin, (ZERO, 0))
        by_coin[coin] = (current_qty + change, current_count + 1)
    return by_coin, len(pending_by_key)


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
        peg_assumption_asset_keys=usdt_peg_asset_keys(instruments),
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
                "reward_income": account_view.reward_income,
                "reward_income_display": account_view.reward_income_display,
                "reward_income_reporting": account_view.reward_income_reporting,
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

    pending_by_coin, pending_import_rows = _pending_binance_quantities(session)
    position_views: list[dict[str, Any]] = []
    pending_position_count = 0
    for position in view.positions:
        is_instrument = position.asset.kind == "instrument"
        instrument = instruments.get(position.asset.id) if is_instrument else None
        is_crypto = bool(
            instrument is not None
            and instrument.asset_type == "crypto"
            and instrument.exchange == "CRYPTO"
        )
        pending_quantity: Decimal | None = None
        pending_row_count = 0
        quantity_status = "complete"
        position_warnings = list(position.warnings)
        if is_crypto:
            pending_value = pending_by_coin.get(position.symbol.upper(), (ZERO, 0))
            pending_quantity = quantize_output(pending_value[0])
            pending_row_count = pending_value[1]
            if pending_row_count > 0:
                quantity_status = "partial"
                pending_position_count += 1
                if "pending_import_quantities" not in position_warnings:
                    position_warnings.insert(0, "pending_import_quantities")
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
                "pending_quantity": pending_quantity,
                "pending_source_row_count": pending_row_count,
                "quantity_status": quantity_status,
                "total_bought_quantity": position.total_bought_quantity,
                "avg_cost": position.avg_cost,
                "cost_basis": position.cost_basis,
                "market_value": position.market_value,
                "unrealized_pnl": position.unrealized_pnl,
                "realized_pnl": position.realized_pnl,
                "dividends": position.dividends,
                "reward_income": position.reward_income,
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
                "reward_income_display": position.reward_income_display,
                "fees_display": position.fees_display,
                "market_value_reporting": position.market_value_reporting,
                "cost_basis_reporting": position.cost_basis_reporting,
                "unrealized_pnl_reporting": position.unrealized_pnl_reporting,
                "price_effect_reporting": position.price_effect_reporting,
                "fx_effect_reporting": position.fx_effect_reporting,
                "reward_income_reporting": position.reward_income_reporting,
                "return_pct_reporting": position.return_pct_reporting,
                "warnings": position_warnings,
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

    valued_positions_value_reporting = ZERO
    unvalued_position_count = 0
    for position in position_views:
        if position["market_value_reporting"] is None:
            unvalued_position_count += 1
        else:
            valued_positions_value_reporting += position["market_value_reporting"]
    partial_total_value_reporting = (
        quantize_output(valued_positions_value_reporting + summary.total_cash_value_reporting)
        if summary.total_cash_value_reporting is not None
        else None
    )
    total_value_complete = summary.total_value_reporting is not None
    summary_warnings = list(summary.warnings)
    if pending_import_rows > 0 and "pending_import_quantities" not in summary_warnings:
        summary_warnings.append("pending_import_quantities")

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
            "reward_income": summary.reward_income,
            "reward_income_reporting": summary.reward_income_reporting,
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
            "valued_positions_value_reporting": quantize_output(
                valued_positions_value_reporting
            ),
            "partial_total_value_reporting": partial_total_value_reporting,
            "unvalued_position_count": unvalued_position_count,
            "total_value_complete": total_value_complete,
            "pending_import_source_rows": pending_import_rows,
            "pending_import_position_count": pending_position_count,
            "warnings": summary_warnings,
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
