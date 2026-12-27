"""M10 Stage 3 Binance CSV plan context, valuation/decision resolution and commit.

Preview and commit share the deterministic pure plan builder
(``binance_import.build_binance_plan``).  This module only reads DB context
(stored verified OHLCV prices, previous BINANCE audit keys, existing crypto
instruments), resolves explicit user decisions/valuations, creates required
crypto instruments and persists transactions + batch + 100% source-row audit
inside the caller-owned transaction.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.time import utc_now_naive
from app.db.models import (
    ImportBatch,
    ImportCandidateMatch,
    ImportSourceRow,
    Instrument,
    OHLCVBar,
    PortfolioTransaction,
)
from app.portfolio_constants import (
    CRYPTO_ASSET_TYPE,
    CRYPTO_CURRENCY,
    CRYPTO_EXCHANGE,
    CRYPTO_TIMEZONE,
)
from app.services import binance_import, portfolio_bulk
from app.services import portfolio as portfolio_service
from app.services.binance_import import (
    BinanceImportError,
    ParsedBinanceFile,
    ParsedBinanceRow,
    row_audit_fields,
)
from app.services.portfolio import TransactionInput
from app.timeframes import bar_is_complete

ZERO = Decimal("0")
ONE = Decimal("1")
_QUANT_8 = Decimal("0.00000001")
_MAX_NOTE = 500

_ALLOWED_ACTIONS: dict[str, set[str]] = {
    "token_migration_confirmation_required": {"confirm", "skip"},
    "transfer_counterparty_decision_required": {"confirm", "skip"},
    "dual_savings_confirmation_required": {"classify_reward", "skip"},
    "convert_valuation_not_1to1": {"classify_swap", "confirm", "skip"},
    "convert_pairing_ambiguous": {"classify_swaps", "skip"},
    "convert_incomplete_group": {"skip"},
    "reward_valuation_required": {"skip"},
    "small_asset_pairing_ambiguous": {"skip"},
    "event_overlap_decision_required": {"skip"},
    "trade_pairing_ambiguous": {"skip"},
    "sell_pairing_ambiguous": {"skip"},
    "spot_funding_pairing_ambiguous": {"skip"},
}


def _to_decimal(value: Any, *, label: str) -> Decimal:
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise BinanceImportError(f"{label} sayı olarak okunamadı.") from exc


def _to_iso_date(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError as exc:
        raise BinanceImportError(f"Geçersiz tarih: {value!r}") from exc


def _context_crypto_instruments(session: Session) -> tuple[dict[str, int], dict[str, Instrument]]:
    instruments = portfolio_service._load_instruments(session)  # noqa: SLF001
    ids: dict[str, int] = {}
    objects: dict[str, Instrument] = {}
    for instrument in instruments.values():
        if (
            instrument.exchange == CRYPTO_EXCHANGE
            and instrument.asset_type == CRYPTO_ASSET_TYPE
            and instrument.currency == CRYPTO_CURRENCY
        ):
            symbol = instrument.symbol.upper()
            ids.setdefault(symbol, instrument.id)
            objects.setdefault(symbol, instrument)
    return ids, objects


def collect_context(
    session: Session,
    parsed: ParsedBinanceFile,
    *,
    file_hash: str,
) -> dict:
    """Read-only DB context for deterministic plan construction."""
    existing_ids, crypto_objects = _context_crypto_instruments(session)

    previous_keys: set[str] = set()
    previous_imported_transactions: dict[str, int] = {}
    previous_pending_source_keys: set[str] = set()
    previous_pending_candidate_keys: set[str] = set()
    previous_pending_groups: dict[str, frozenset[str]] = {}
    same_file_imported = False
    batches = session.scalars(
        select(ImportBatch).where(
            ImportBatch.broker == "BINANCE",
            ImportBatch.status.in_(("committed", "partial")),
        )
    ).all()
    if batches:
        same_file_imported = any(batch.file_hash == file_hash for batch in batches)
        batch_ids = [batch.id for batch in batches]
        keys = session.scalars(
            select(ImportSourceRow.source_event_candidate_key).where(
                ImportSourceRow.batch_id.in_(batch_ids),
                ImportSourceRow.source_event_candidate_key.is_not(None),
                # already_pending references are audited as already_imported in
                # follow-up batches; they must not hide the original pending row
                # from re-preview counters.
                ImportSourceRow.action.not_in(("pending", "already_imported")),
            )
        ).all()
        previous_keys = {str(key) for key in keys if key}
        imported_rows = session.execute(
            select(
                ImportSourceRow.source_event_candidate_key,
                ImportSourceRow.transaction_id,
            ).where(
                ImportSourceRow.batch_id.in_(batch_ids),
                ImportSourceRow.source_event_candidate_key.is_not(None),
                ImportSourceRow.action == "imported",
                ImportSourceRow.transaction_id.is_not(None),
            )
        ).all()
        for source_key, transaction_id in imported_rows:
            if source_key and transaction_id is not None:
                previous_imported_transactions[str(source_key)] = int(transaction_id)
        pending_rows = session.execute(
            select(
                ImportSourceRow.batch_id,
                ImportSourceRow.source_event_candidate_key,
                ImportSourceRow.event_group_id,
            ).where(
                ImportSourceRow.batch_id.in_(batch_ids),
                ImportSourceRow.source_event_candidate_key.is_not(None),
                ImportSourceRow.action == "pending",
            )
        ).all()
        grouped: dict[str, set[str]] = defaultdict(set)
        for batch_id, source_key, event_group_id in pending_rows:
            if not source_key:
                continue
            key_text = str(source_key)
            previous_pending_source_keys.add(key_text)
            if event_group_id:
                grouped[f"{batch_id}:{event_group_id}"].add(key_text)
        previous_pending_groups = {
            group_id: frozenset(values) for group_id, values in grouped.items() if values
        }
        candidate_keys = session.scalars(
            select(ImportCandidateMatch.candidate_key).where(
                ImportCandidateMatch.batch_id.in_(batch_ids)
            )
        ).all()
        previous_pending_candidate_keys = {str(key) for key in candidate_keys if key}

    # Verified stored 1d OHLCV close on exact coin/date (complete bars only).
    needed_dates: dict[str, set[str]] = defaultdict(set)
    reward_ops = set(binance_import._REWARD_CATEGORIES)  # noqa: SLF001
    for row in parsed.rows:
        if (
            row.coin
            and row.executed_at
            and row.operation
            in {
                *reward_ops,
                "Small Assets Exchange BNB",
                "Binance Convert",
            }
            and row.status not in {"error", "unsupported"}
        ):
            needed_dates[row.coin.upper()].add(row.executed_at.date().isoformat())

    now = utc_now_naive()
    verified_prices: dict[tuple[str, str], str] = {}
    for coin, dates in sorted(needed_dates.items()):
        instrument = crypto_objects.get(coin)
        if instrument is None or not dates:
            continue
        date_list = sorted(dates)
        for start in range(0, len(date_list), 400):
            chunk = date_list[start : start + 400]
            bars = session.scalars(
                select(OHLCVBar)
                .where(
                    OHLCVBar.instrument_id == instrument.id,
                    OHLCVBar.timeframe == "1d",
                    OHLCVBar.bar_date.in_([date.fromisoformat(item) for item in chunk]),
                )
                .order_by(OHLCVBar.bar_date.desc(), OHLCVBar.bar_timestamp.desc())
            ).all()
            for bar in bars:
                key = (coin, bar.bar_date.isoformat())
                if key in verified_prices:
                    continue
                if not bar_is_complete(
                    "1d",
                    bar.bar_date,
                    bar.bar_timestamp,
                    timezone_name=instrument.timezone,
                    now=now,
                    exchange=instrument.exchange,
                ):
                    continue
                price = Decimal(str(bar.close)).quantize(_QUANT_8)
                if price > ZERO:
                    verified_prices[key] = format(price, "f")

    crypto_id_to_symbol = {
        instrument.id: symbol for symbol, instrument in crypto_objects.items()
    }
    existing_holdings: list[tuple[str, str, str]] = []
    previous_external_transfer_signatures: list[tuple[str, str, str]] = []
    previous_external_transfer_signature_transactions: list[tuple[str, str, str, int]] = []
    existing_qty: dict[str, Decimal] = defaultdict(Decimal)
    existing_cost_state: dict[str, bool] = {}
    existing_opening_balance_coins: set[str] = set()
    if crypto_id_to_symbol:
        ordered_txs = session.scalars(
            select(PortfolioTransaction).order_by(
                PortfolioTransaction.executed_at, PortfolioTransaction.id
            )
        ).all()
        for tx in ordered_txs:
            deltas: dict[str, Decimal] = defaultdict(Decimal)
            known_acquisitions: dict[str, bool] = {}
            primary = crypto_id_to_symbol.get(tx.instrument_id)
            secondary = crypto_id_to_symbol.get(tx.secondary_instrument_id)
            fee_asset = crypto_id_to_symbol.get(tx.fee_instrument_id)
            if tx.transaction_type == "EXTERNAL_TRANSFER_IN" and primary is not None:
                signature = (
                    tx.executed_at.isoformat(timespec="seconds"),
                    primary.upper(),
                    format(tx.quantity.normalize(), "f"),
                )
                previous_external_transfer_signatures.append(signature)
                previous_external_transfer_signature_transactions.append(
                    (*signature, int(tx.id))
                )
            kind = tx.transaction_type
            if primary is not None:
                if kind == "OPENING_BALANCE":
                    existing_opening_balance_coins.add(primary)
                if kind in {
                    "OPENING_BALANCE",
                    "REWARD",
                    "EXTERNAL_TRANSFER_IN",
                    "TOKEN_MIGRATION_IN",
                    "ASSET_TRANSFER_IN",
                }:
                    deltas[primary] += tx.quantity
                    known_acquisitions[primary] = (
                        tx.total_value is not None
                        or kind in {"TOKEN_MIGRATION_IN", "ASSET_TRANSFER_IN"}
                    )
                elif kind in {
                    "SELL",
                    "TOKEN_MIGRATION_OUT",
                    "ASSET_TRANSFER_OUT",
                    "EXTERNAL_TRANSFER_OUT",
                }:
                    deltas[primary] -= tx.quantity
                elif kind == "BUY":
                    deltas[primary] += tx.quantity
                    known_acquisitions[primary] = True
                elif kind in {"SWAP", "SMALL_ASSET_EXCHANGE"}:
                    deltas[primary] -= tx.quantity
            if secondary is not None and tx.secondary_quantity is not None:
                if kind == "BUY" and primary is not None:
                    deltas[secondary] -= tx.secondary_quantity
                elif kind == "SELL":
                    deltas[secondary] += tx.secondary_quantity
                    known_acquisitions[secondary] = True
                elif kind == "SWAP":
                    deltas[secondary] += tx.secondary_quantity
                    known_acquisitions[secondary] = bool(
                        existing_cost_state.get(primary or "", False)
                    )
                elif kind == "SMALL_ASSET_EXCHANGE":
                    deltas[secondary] += tx.secondary_quantity
                    known_acquisitions[secondary] = tx.total_value is not None
            if fee_asset is not None and tx.fee_quantity is not None:
                deltas[fee_asset] -= tx.fee_quantity
            executed_iso = tx.executed_at.isoformat()
            for coin, delta in sorted(deltas.items()):
                if delta == ZERO:
                    continue
                existing_holdings.append((coin, executed_iso, format(delta, "f")))
                previous_qty = existing_qty[coin]
                new_qty = previous_qty + delta
                existing_qty[coin] = new_qty
                if delta > 0:
                    added_known = known_acquisitions.get(coin, True)
                    if previous_qty == ZERO:
                        existing_cost_state[coin] = added_known
                    else:
                        existing_cost_state[coin] = (
                            existing_cost_state.get(coin, False) and added_known
                        )
                elif new_qty == ZERO:
                    existing_cost_state[coin] = True
    existing_holdings.sort(key=lambda item: (item[1], item[0]))
    existing_cost_known = {
        coin: bool(existing_cost_state.get(coin, True))
        for coin, quantity in existing_qty.items()
        if quantity > ZERO
    }

    return {
        "existing_instruments": existing_ids,
        "existing_holdings": existing_holdings,
        "existing_cost_known": existing_cost_known,
        "existing_opening_balance_coins": sorted(existing_opening_balance_coins),
        "previous_external_transfer_signatures": previous_external_transfer_signatures,
        "previous_external_transfer_transactions": (
            previous_external_transfer_signature_transactions
        ),
        "previous_candidate_keys": previous_keys,
        "previous_imported_transactions": previous_imported_transactions,
        "previous_pending_source_keys": previous_pending_source_keys,
        "previous_pending_candidate_keys": previous_pending_candidate_keys,
        "previous_pending_groups": previous_pending_groups,
        "same_file_imported": same_file_imported,
        "verified_prices": verified_prices,
    }


def build_preview(
    session: Session,
    parsed: ParsedBinanceFile,
    *,
    file_hash: str,
    file_name: str | None = None,
) -> dict[str, Any]:
    context = collect_context(session, parsed, file_hash=file_hash)
    preview, _plan = binance_import.build_binance_plan(
        parsed,
        file_name=file_name,
        file_hash=file_hash,
        context=context,
    )
    return preview


# ---------------------------------------------------------------------------
# User decisions / valuations
# ---------------------------------------------------------------------------


def _parse_decisions(raw_items: list[Any]) -> dict[str, dict[str, Any]]:
    decisions: dict[str, dict[str, Any]] = {}
    for item in raw_items or []:
        if not isinstance(item, dict):
            raise BinanceImportError("Olay kararı geçersiz biçimde.")
        event_group_id = str(item.get("event_group_id") or "").strip()
        decision_code = str(item.get("decision_code") or "").strip()
        action = str(item.get("action") or "").strip().lower()
        if not event_group_id or not decision_code or not action:
            raise BinanceImportError(
                "Olay kararı event_group_id, decision_code ve action gerektirir."
            )
        allowed = _ALLOWED_ACTIONS.get(decision_code)
        if allowed is None:
            raise BinanceImportError(f"Bilinmeyen karar kodu: {decision_code!r}")
        if action not in allowed:
            raise BinanceImportError(
                f"{decision_code} için geçersiz karar eylemi: {action!r} "
                f"(izinli: {', '.join(sorted(allowed))})."
            )
        valuation = item.get("valuation")
        valuation_method = item.get("valuation_method")
        if valuation_method is not None:
            valuation_method = str(valuation_method).strip().lower() or None
        parsed_decision = {
            "event_group_id": event_group_id,
            "decision_code": decision_code,
            "action": action,
            "valuation": _to_decimal(valuation, label="Karar değeri")
            if valuation is not None
            else None,
            "valuation_method": valuation_method,
            "pairs": list(item.get("pairs") or []),
        }
        existing = decisions.setdefault(event_group_id, {})
        if decision_code in existing:
            raise BinanceImportError(
                f"Aynı olay/karar kodu için birden fazla karar gönderildi: "
                f"{event_group_id}/{decision_code}."
            )
        existing[decision_code] = parsed_decision
    return decisions


def _parse_valuations(raw_items: list[Any]) -> dict[str, dict[Any, Any]]:
    by_source: dict[int, dict[str, Any]] = {}
    by_event: dict[str, dict[str, Any]] = {}
    by_coin_date: dict[tuple[str, str], dict[str, Any]] = {}
    for item in raw_items or []:
        if not isinstance(item, dict):
            raise BinanceImportError("Değerleme girdisi geçersiz biçimde.")
        source_index = item.get("source_index")
        event_group_id = item.get("event_group_id")
        coin = item.get("coin")
        date_value = item.get("date")
        price_raw = item.get("price")
        total_raw = item.get("total_value")
        method_raw = item.get("valuation_method")
        source_index_int: int | None = None
        if source_index is not None:
            try:
                source_index_int = int(source_index)
            except (TypeError, ValueError) as exc:
                raise BinanceImportError("Değerleme source_index geçersiz.") from exc
        event_group_text = (
            str(event_group_id).strip() if event_group_id not in (None, "") else None
        )
        coin_text = str(coin).strip().upper() if coin not in (None, "") else None
        date_iso = _to_iso_date(date_value) if date_value not in (None, "") else None
        if (
            source_index_int is None
            and event_group_text is None
            and (not coin_text or not date_iso)
        ):
            raise BinanceImportError(
                "Değerleme source_index, event_group_id veya coin+date ile eşlenmelidir."
            )
        price = (
            _to_decimal(price_raw, label="Değerleme fiyatı") if price_raw is not None else None
        )
        total_value = (
            _to_decimal(total_raw, label="Değerleme toplam değeri")
            if total_raw is not None
            else None
        )
        if price is None and total_value is None:
            raise BinanceImportError("Değerleme fiyat veya toplam değer içermelidir.")
        if price is not None and price < ZERO:
            raise BinanceImportError("Değerleme fiyatı negatif olamaz.")
        if total_value is not None and total_value < ZERO:
            raise BinanceImportError("Değerleme toplam değeri negatif olamaz.")
        method = str(method_raw).strip().lower() if method_raw not in (None, "") else None
        if method is None:
            if price is not None or (total_value is not None and total_value > ZERO):
                method = "manual_value"
            elif total_value is not None and total_value == ZERO:
                raise BinanceImportError(
                    "Sıfır değer için valuation_method='zero_cost' açıkça belirtilmelidir."
                )
        if method not in {"manual_value", "verified_price", "zero_cost"}:
            raise BinanceImportError(f"Geçersiz değerleme yöntemi: {method_raw!r}")
        if method == "zero_cost":
            if total_value is None or total_value != ZERO:
                raise BinanceImportError(
                    "zero_cost değerlemesinde total_value 0 olmalıdır; otomatik sıfır maliyet "
                    "kullanılamaz."
                )
            if price not in (None, ZERO):
                raise BinanceImportError("zero_cost değerlemesinde pozitif fiyat kullanılamaz.")
        else:
            if price is not None and price == ZERO:
                raise BinanceImportError("Değerlenmiş fiyat pozitif olmalıdır.")
            if total_value is not None and total_value == ZERO:
                raise BinanceImportError(
                    "Değerlenmiş toplam değer pozitif olmalıdır (sıfır için zero_cost kullanın)."
                )
        entry = {
            "source_index": source_index_int,
            "event_group_id": event_group_text,
            "coin": coin_text,
            "date": date_iso,
            "price": price,
            "total_value": total_value,
            "valuation_method": method,
        }
        if event_group_text:
            by_event[event_group_text] = entry
        if source_index_int is not None:
            by_source[source_index_int] = entry
        if coin_text and date_iso:
            by_coin_date[(coin_text, date_iso)] = entry
    return {
        "by_source": by_source,
        "by_event": by_event,
        "by_coin_date": by_coin_date,
    }


def _find_valuation(
    valuations: dict[str, dict[Any, Any]],
    *,
    event_group_id: str,
    source_rows: list[int],
    coin: str | None,
    date_iso: str | None,
) -> tuple[dict[str, Any] | None, str | None]:
    entry = valuations["by_event"].get(event_group_id)
    if entry is not None:
        return entry, "event_group_id"
    for index in source_rows:
        entry = valuations["by_source"].get(index)
        if entry is not None:
            return entry, "source_index"
    if coin and date_iso:
        entry = valuations["by_coin_date"].get((coin.upper(), date_iso))
        if entry is not None:
            return entry, "coin_date"
    return None, None


def _valuation_amount(
    entry: dict[str, Any],
    *,
    locator: str | None,
    quantity: Decimal | None,
    coin_date_match_count: int,
    allow_zero_cost: bool,
    label: str,
) -> tuple[Decimal | None, str | None]:
    method = entry.get("valuation_method")
    price = entry.get("price")
    total_value = entry.get("total_value")
    if method == "zero_cost":
        if not allow_zero_cost:
            raise BinanceImportError(f"{label} için sıfır maliyet kullanılamaz.")
        return ZERO, "zero_cost"
    if price is not None:
        if quantity is None or quantity <= ZERO:
            raise BinanceImportError(f"{label} için miktar bulunamadı; fiyat uygulanamaz.")
        total = (price * quantity).quantize(_QUANT_8)
    else:
        assert total_value is not None
        if locator == "coin_date" and coin_date_match_count > 1:
            raise BinanceImportError(
                f"{label}: coin+date toplam değeri {coin_date_match_count} satıra belirsiz "
                "uygulanır; satır bazlı source_index veya birim fiyat (price) kullanın."
            )
        total = total_value
    if total <= ZERO:
        raise BinanceImportError(f"{label} için toplam değer pozitif olmalıdır.")
    if method not in {"manual_value", "verified_price"}:
        raise BinanceImportError(f"{label} için geçersiz değerleme yöntemi.")
    return total, method


# ---------------------------------------------------------------------------
# Transaction spec helpers
# ---------------------------------------------------------------------------


def _event_datetime(event: dict) -> datetime:
    value = event.get("executed_at")
    if not value:
        raise BinanceImportError("Olay zamanı eksik.")
    try:
        return datetime.fromisoformat(str(value))
    except ValueError as exc:
        raise BinanceImportError(f"Olay zamanı okunamadı: {value!r}") from exc


def _decimal_event(event: dict, key: str) -> Decimal:
    value = event.get(key)
    if value is None:
        raise BinanceImportError(f"Olay alanı eksik: {key}")
    return _to_decimal(value, label=key)


def _note(file_hash: str, label: str) -> str:
    return f"Binance import {file_hash[:8]} | {label}"[:_MAX_NOTE]


def _spec(
    *,
    kind: str,
    primary_coin: str,
    quantity: Decimal,
    unit_price: Decimal,
    source_indexes: list[int],
    executed_at: datetime,
    secondary_coin: str | None = None,
    secondary_quantity: Decimal | None = None,
    fee_coin: str | None = None,
    fee_quantity: Decimal | None = None,
    fee: Decimal = ZERO,
    total_value: Decimal | None = None,
    valuation_method: str | None = None,
    settlement_conversion_method: str | None = None,
    fee_audits: list[dict[str, Any]] | None = None,
    transfer_group_id: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    return {
        "transaction_type": kind,
        "primary_coin": primary_coin.upper(),
        "quantity": quantity,
        "unit_price": unit_price,
        "fee": fee,
        "secondary_coin": secondary_coin.upper() if secondary_coin else None,
        "secondary_quantity": secondary_quantity,
        "fee_coin": fee_coin.upper() if fee_coin else None,
        "fee_quantity": fee_quantity,
        "total_value": total_value,
        "valuation_method": valuation_method,
        "settlement_conversion_method": settlement_conversion_method,
        "fee_audits": fee_audits,
        "transfer_group_id": transfer_group_id,
        "executed_at": executed_at,
        "source_indexes": sorted(set(source_indexes)),
        "note": note,
    }


def _trade_specs(event: dict, file_hash: str) -> tuple[str, list[dict[str, Any]]]:
    kind = event["kind"]
    base_coin = event.get("base_coin")
    settlement_coin = event.get("settlement_coin")
    if not base_coin or not settlement_coin:
        raise BinanceImportError("Trade olayı base/settlement coin içermiyor.")
    base_qty = _decimal_event(event, "base_quantity")
    settlement_qty = _decimal_event(event, "settlement_quantity")
    fee_coin = event.get("fee_coin")
    fee_qty = (
        _decimal_event(event, "fee_quantity")
        if fee_coin and event.get("fee_quantity")
        else ZERO
    )
    if base_qty <= ZERO or settlement_qty <= ZERO:
        raise BinanceImportError("Trade miktarları pozitif olmalıdır.")
    executed_at = _event_datetime(event)
    source_rows = list(event.get("source_rows", []))
    if kind == "BUY":
        if fee_coin == base_coin and fee_qty > ZERO:
            net_base = base_qty - fee_qty
            if net_base <= ZERO:
                raise BinanceImportError("Alışta ücret taban varlığın tamamını aşamaz.")
            unit_price = (settlement_qty / net_base).quantize(_QUANT_8)
            return "BUY", [
                _spec(
                    kind="BUY",
                    primary_coin=base_coin,
                    quantity=net_base,
                    unit_price=unit_price,
                    secondary_coin=settlement_coin,
                    secondary_quantity=settlement_qty,
                    source_indexes=source_rows,
                    executed_at=executed_at,
                    note=_note(file_hash, "BUY"),
                )
            ]
        if fee_coin == settlement_coin and fee_qty > ZERO:
            total_settlement = settlement_qty + fee_qty
            unit_price = (total_settlement / base_qty).quantize(_QUANT_8)
            return "BUY", [
                _spec(
                    kind="BUY",
                    primary_coin=base_coin,
                    quantity=base_qty,
                    unit_price=unit_price,
                    secondary_coin=settlement_coin,
                    secondary_quantity=total_settlement,
                    source_indexes=source_rows,
                    executed_at=executed_at,
                    note=_note(file_hash, "BUY"),
                )
            ]
        unit_price = (settlement_qty / base_qty).quantize(_QUANT_8)
        fee_fields: dict[str, Any] = {}
        if fee_coin and fee_qty > ZERO:
            fee_fields = {"fee_coin": fee_coin, "fee_quantity": fee_qty}
        return "BUY", [
            _spec(
                kind="BUY",
                primary_coin=base_coin,
                quantity=base_qty,
                unit_price=unit_price,
                secondary_coin=settlement_coin,
                secondary_quantity=settlement_qty,
                source_indexes=source_rows,
                executed_at=executed_at,
                note=_note(file_hash, "BUY"),
                **fee_fields,
            )
        ]
    if kind == "SELL":
        if fee_coin == base_coin and fee_qty > ZERO:
            total_base = base_qty + fee_qty
            unit_price = (settlement_qty / total_base).quantize(_QUANT_8)
            return "SELL", [
                _spec(
                    kind="SELL",
                    primary_coin=base_coin,
                    quantity=total_base,
                    unit_price=unit_price,
                    secondary_coin=settlement_coin,
                    secondary_quantity=settlement_qty,
                    source_indexes=source_rows,
                    executed_at=executed_at,
                    note=_note(file_hash, "SELL"),
                )
            ]
        if fee_coin == settlement_coin and fee_qty > ZERO:
            net_settlement = settlement_qty - fee_qty
            if net_settlement <= ZERO:
                raise BinanceImportError("Satışta ücret settlement tutarının tamamını aşamaz.")
            unit_price = (net_settlement / base_qty).quantize(_QUANT_8)
            return "SELL", [
                _spec(
                    kind="SELL",
                    primary_coin=base_coin,
                    quantity=base_qty,
                    unit_price=unit_price,
                    secondary_coin=settlement_coin,
                    secondary_quantity=net_settlement,
                    source_indexes=source_rows,
                    executed_at=executed_at,
                    note=_note(file_hash, "SELL"),
                )
            ]
        unit_price = (settlement_qty / base_qty).quantize(_QUANT_8)
        fee_fields = {}
        if fee_coin and fee_qty > ZERO:
            fee_fields = {"fee_coin": fee_coin, "fee_quantity": fee_qty}
        return "SELL", [
            _spec(
                kind="SELL",
                primary_coin=base_coin,
                quantity=base_qty,
                unit_price=unit_price,
                secondary_coin=settlement_coin,
                secondary_quantity=settlement_qty,
                source_indexes=source_rows,
                executed_at=executed_at,
                note=_note(file_hash, "SELL"),
                **fee_fields,
            )
        ]
    raise BinanceImportError(f"Desteklenmeyen trade türü: {kind!r}")


def _build_specs_for_event(
    event: dict,
    *,
    resolution: dict[str, Any],
    file_hash: str,
    rows_by_index: dict[int, ParsedBinanceRow],
) -> list[dict[str, Any]]:
    kind = event["kind"]
    source_rows = list(event.get("source_rows", []))
    executed_at = _event_datetime(event)
    action = resolution["action"]
    if action != "import":
        return []
    if kind in {"BUY", "SELL"}:
        specs = _trade_specs(event, file_hash)[1]
        base_coin = str(event.get("base_coin") or "").upper()
        settlement_coin = str(event.get("settlement_coin") or "").upper()
        fee_coin = str(event.get("fee_coin") or "").upper() or None
        fee_quantity = (
            _to_decimal(event["fee_quantity"], label="Ücret miktarı")
            if fee_coin and event.get("fee_quantity")
            else ZERO
        )
        method = "PEG_ASSUMPTION" if settlement_coin == "USDT" else None
        fee_audits: list[dict[str, Any]] | None = None
        if fee_coin and fee_quantity > ZERO:
            treatment = "separate_fee"
            if fee_coin == base_coin:
                treatment = "netted_base"
            elif fee_coin == settlement_coin:
                treatment = "netted_settlement"
            fee_audits = [
                {
                    "coin": fee_coin,
                    "quantity": format(fee_quantity.normalize(), "f"),
                    "treatment": treatment,
                }
            ]
        for spec in specs:
            spec["settlement_conversion_method"] = method
            spec["fee_audits"] = fee_audits
        return specs
    if kind == "SMALL_ASSET_EXCHANGE":
        source_row = rows_by_index.get(event.get("source_row_index"))
        bnb_row = rows_by_index.get(event.get("bnb_row_index"))
        if source_row is None or bnb_row is None:
            raise BinanceImportError("Small Assets Exchange kaynak/BNB satırı bulunamadı.")
        source_coin = event.get("source_coin") or source_row.coin
        source_qty = _decimal_event(event, "source_quantity")
        bnb_qty = _decimal_event(event, "bnb_quantity")
        if not source_coin or source_qty <= ZERO or bnb_qty <= ZERO:
            raise BinanceImportError("Small Assets Exchange miktarları geçersiz.")
        return [
            _spec(
                kind="SMALL_ASSET_EXCHANGE",
                primary_coin=source_coin,
                quantity=source_qty,
                unit_price=ONE,
                secondary_coin="BNB",
                secondary_quantity=bnb_qty,
                source_indexes=source_rows,
                executed_at=executed_at,
                total_value=resolution.get("total_value"),
                valuation_method=resolution.get("valuation_method"),
                note=_note(file_hash, "SMALL_ASSET_EXCHANGE"),
            )
        ]
    if kind in {"REWARD", "UNCERTAIN_REWARD"}:
        row_index = event.get("row_index")
        row = rows_by_index.get(row_index) if row_index is not None else None
        if row is None or row.coin is None or row.change is None:
            raise BinanceImportError("Ödül kaynak satırı bulunamadı.")
        total_value = resolution.get("total_value")
        valuation_method = resolution.get("valuation_method")
        if total_value is None:
            raise BinanceImportError("Ödül değeri çözümlenmedi.")
        label = event.get("reward_category") or (
            "dual_savings" if kind == "UNCERTAIN_REWARD" else "reward"
        )
        return [
            _spec(
                kind="REWARD",
                primary_coin=row.coin,
                quantity=abs(row.change),
                unit_price=ZERO,
                source_indexes=[row.index],
                executed_at=executed_at,
                total_value=total_value,
                valuation_method=valuation_method,
                note=_note(file_hash, f"REWARD:{label}"),
            )
        ]
    if kind == "SWAP":
        if resolution.get("swap_mode") == "single":
            out_coin = event.get("out_coin")
            in_coin = event.get("in_coin")
            out_qty = _decimal_event(event, "out_quantity")
            in_qty = _decimal_event(event, "in_quantity")
            total_value = resolution.get("total_value")
            if not out_coin or not in_coin or total_value is None or total_value <= ZERO:
                raise BinanceImportError("Convert takas değeri çözümlenmedi.")
            unit_price = (total_value / out_qty).quantize(_QUANT_8)
            if unit_price <= ZERO:
                raise BinanceImportError("Convert birim fiyatı pozitif değil.")
            return [
                _spec(
                    kind="SWAP",
                    primary_coin=out_coin,
                    quantity=out_qty,
                    unit_price=unit_price,
                    secondary_coin=in_coin,
                    secondary_quantity=in_qty,
                    source_indexes=source_rows,
                    executed_at=executed_at,
                    note=_note(file_hash, "SWAP"),
                )
            ]
        specs: list[dict[str, Any]] = []
        for pair in resolution.get("pairs", []):
            out_row = rows_by_index[int(pair["out_index"])]
            in_row = rows_by_index[int(pair["in_index"])]
            if (
                out_row.coin is None
                or in_row.coin is None
                or out_row.change is None
                or in_row.change is None
                or out_row.change >= ZERO
                or in_row.change <= ZERO
            ):
                raise BinanceImportError("Convert eşleştirmesi yön/coin açısından geçersiz.")
            out_qty = abs(out_row.change)
            in_qty = abs(in_row.change)
            usd_value = _to_decimal(pair["usd_value"], label="Convert USD değeri")
            if usd_value <= ZERO:
                raise BinanceImportError("Convert USD değeri pozitif olmalıdır.")
            unit_price = (usd_value / out_qty).quantize(_QUANT_8)
            if unit_price <= ZERO:
                raise BinanceImportError("Convert birim fiyatı pozitif değil.")
            specs.append(
                _spec(
                    kind="SWAP",
                    primary_coin=out_row.coin,
                    quantity=out_qty,
                    unit_price=unit_price,
                    secondary_coin=in_row.coin,
                    secondary_quantity=in_qty,
                    source_indexes=[out_row.index, in_row.index],
                    executed_at=out_row.executed_at or executed_at,
                    note=_note(file_hash, "SWAP"),
                )
            )
        if not specs:
            raise BinanceImportError("Convert çoklu eşleştirmesi boş.")
        return specs
    if kind == "TOKEN_MIGRATION":
        out_index = event.get("out_row_index")
        in_index = event.get("in_row_index")
        out_row = rows_by_index.get(out_index) if out_index is not None else None
        in_row = rows_by_index.get(in_index) if in_index is not None else None
        if (
            out_row is None
            or in_row is None
            or out_row.coin is None
            or in_row.coin is None
            or out_row.change is None
            or in_row.change is None
            or out_row.change >= ZERO
            or in_row.change <= ZERO
            or out_row.coin == in_row.coin
        ):
            raise BinanceImportError(
                "Token migration çifti doğrulanamadı; onaylanmış çıkış/giriş satırı yok."
            )
        group_id = f"tm-{event['event_group_id']}"[:64]
        return [
            _spec(
                kind="TOKEN_MIGRATION_OUT",
                primary_coin=out_row.coin,
                quantity=abs(out_row.change),
                unit_price=ONE,
                source_indexes=[out_row.index],
                executed_at=out_row.executed_at or executed_at,
                transfer_group_id=group_id,
                note=_note(file_hash, "TOKEN_MIGRATION"),
            ),
            _spec(
                kind="TOKEN_MIGRATION_IN",
                primary_coin=in_row.coin,
                quantity=abs(in_row.change),
                unit_price=ONE,
                source_indexes=[in_row.index],
                executed_at=in_row.executed_at or executed_at,
                transfer_group_id=group_id,
                note=_note(file_hash, "TOKEN_MIGRATION"),
            ),
        ]
    if kind == "ASSET_TRANSFER":
        row_index = event.get("row_index")
        row = rows_by_index.get(row_index) if row_index is not None else None
        if row is None or row.coin is None or row.change is None:
            raise BinanceImportError("Thirdparty transfer satırı bulunamadı.")
        tx_type = "EXTERNAL_TRANSFER_IN" if row.change > ZERO else "EXTERNAL_TRANSFER_OUT"
        source_account = resolution.get("external_source_account")
        label = "THIRDPARTY_TRANSFER"
        if tx_type == "EXTERNAL_TRANSFER_IN" and source_account:
            label = f"EXTERNAL_TRANSFER_IN | source={source_account}"
        return [
            _spec(
                kind=tx_type,
                primary_coin=row.coin,
                quantity=abs(row.change),
                unit_price=ONE,
                source_indexes=[row.index],
                executed_at=row.executed_at or executed_at,
                total_value=None,
                valuation_method=None,
                note=_note(file_hash, label),
            )
        ]
    raise BinanceImportError(f"Olay işlem türüne eşlenemedi: {kind!r}")


def _ensure_crypto_instruments(session: Session, coins: set[str]) -> dict[str, int]:
    existing_ids, _objects = _context_crypto_instruments(session)
    missing = sorted(coin for coin in coins if coin not in existing_ids)
    if missing:
        session.add_all(
            [
                Instrument(
                    symbol=coin,
                    exchange=CRYPTO_EXCHANGE,
                    currency=CRYPTO_CURRENCY,
                    asset_type=CRYPTO_ASSET_TYPE,
                    name=coin,
                    timezone=CRYPTO_TIMEZONE,
                    is_active=True,
                )
                for coin in missing
            ]
        )
        session.flush()
        existing_ids, _ = _context_crypto_instruments(session)
    return existing_ids


def _build_transaction_input(
    spec: dict[str, Any],
    *,
    account_id: int,
    instrument_ids: dict[str, int],
) -> TransactionInput:
    primary_id = instrument_ids.get(spec["primary_coin"])
    if primary_id is None:
        raise BinanceImportError(f"Enstrüman oluşturulamadı: {spec['primary_coin']}")
    secondary_id = None
    if spec.get("secondary_coin"):
        secondary_id = instrument_ids.get(spec["secondary_coin"])
        if secondary_id is None:
            raise BinanceImportError(f"İkincil enstrüman oluşturulamadı: {spec['secondary_coin']}")
    fee_id = None
    if spec.get("fee_coin"):
        fee_id = instrument_ids.get(spec["fee_coin"])
        if fee_id is None:
            raise BinanceImportError(f"Ücret enstrümanı oluşturulamadı: {spec['fee_coin']}")
    fee_audits = spec.get("fee_audits") or None
    if fee_audits:
        resolved_fee_audits = []
        for audit in fee_audits:
            coin = str(audit["coin"]).upper()
            instrument_id = instrument_ids.get(coin)
            if instrument_id is None:
                raise BinanceImportError(f"Ücret audit enstrümanı oluşturulamadı: {coin}")
            resolved_fee_audits.append(
                {
                    "instrument_id": instrument_id,
                    "symbol": coin,
                    "quantity": audit["quantity"],
                    "treatment": audit["treatment"],
                }
            )
        fee_audits = resolved_fee_audits
    return TransactionInput(
        account_id=account_id,
        transaction_type=spec["transaction_type"],
        executed_at=spec["executed_at"],
        quantity=spec["quantity"],
        unit_price=spec["unit_price"],
        fee=spec.get("fee", ZERO),
        currency=CRYPTO_CURRENCY,
        fx_rate=ONE,
        instrument_id=primary_id,
        secondary_instrument_id=secondary_id,
        secondary_quantity=spec.get("secondary_quantity"),
        fee_instrument_id=fee_id,
        fee_quantity=spec.get("fee_quantity"),
        total_value=spec.get("total_value"),
        valuation_method=spec.get("valuation_method"),
        settlement_conversion_method=spec.get("settlement_conversion_method"),
        fee_audit_json=fee_audits,
        transfer_group_id=spec.get("transfer_group_id"),
        note=spec.get("note"),
    )


def _validate_event_decision_targets(
    decisions: dict[str, dict[str, Any]],
    events_by_id: dict[str, dict],
) -> None:
    for event_group_id, by_code in decisions.items():
        event = events_by_id.get(event_group_id)
        if event is None:
            raise BinanceImportError(
                f"Karar bilinmeyen olay grubuna ait: {event_group_id!r}."
            )
        if event.get("overlap_status") == "already_imported":
            raise BinanceImportError(
                f"Zaten içe aktarılmış olay için karar gönderilemez: {event_group_id}."
            )
        event_codes = set(event.get("decision_codes") or [])
        for code, decision in by_code.items():
            if code not in event_codes:
                raise BinanceImportError(
                    f"Olay {event_group_id} için {code} karar kodu gerekli değil."
                )
            if code in {"convert_pairing_ambiguous"} and decision["action"] == "classify_swaps":
                pairs = decision.get("pairs") or []
                if not pairs:
                    raise BinanceImportError(
                        "Çok bacaklı Convert için pairs eşleştirmesi zorunludur."
                    )
                for pair in pairs:
                    if not isinstance(pair, dict):
                        raise BinanceImportError("Convert pairs girdisi geçersiz.")
                    try:
                        out_index = int(pair.get("out_index"))
                        in_index = int(pair.get("in_index"))
                        _to_decimal(pair.get("usd_value"), label="Convert USD değeri")
                    except (TypeError, ValueError) as exc:
                        raise BinanceImportError(
                            "Convert pair out_index/in_index/usd_value zorunludur."
                        ) from exc
                    if (
                        out_index not in event["source_rows"]
                        or in_index not in event["source_rows"]
                    ):
                        raise BinanceImportError(
                            "Convert pair satırları olayın kaynak satırları içinde olmalıdır."
                        )


def commit_import(
    session: Session,
    parsed: ParsedBinanceFile,
    *,
    file_hash: str,
    body: dict[str, Any],
    file_name: str | None = None,
    file_size: int = 0,
) -> dict[str, Any]:
    """Atomically import a Binance plan; caller owns the outer commit/rollback."""
    body_file_hash = str(body.get("file_hash") or "")
    if body_file_hash.lower() != file_hash.lower():
        raise BinanceImportError(
            "Dosya, önizlemenin yapıldığı dosyayla aynı değil (hash uyuşmazlığı)."
        )
    context = collect_context(session, parsed, file_hash=file_hash)
    preview, plan = binance_import.build_binance_plan(
        parsed,
        file_name=file_name,
        file_hash=file_hash,
        context=context,
    )
    _ = preview
    submitted_plan_hash = str(body.get("plan_hash") or "")
    if not submitted_plan_hash or submitted_plan_hash != plan["plan_hash"]:
        raise BinanceImportError(
            "Plan hash uyuşmuyor; dosya veya veritabanı durumu değişmiş olabilir. "
            "Lütfen dosyayı yeniden önizleyip onaylayın."
        )
    if plan["same_file_imported"]:
        raise BinanceImportError(
            "Aynı Binance dosyası (file_hash) daha önce içe aktarıldı; tekrar içe aktarma "
            "engellendi."
        )

    rows: list[ParsedBinanceRow] = plan["rows"]
    rows_by_index: dict[int, ParsedBinanceRow] = plan["rows_by_index"]
    events: list[dict] = plan["events"]
    events_by_id = {event["event_group_id"]: event for event in events}

    error_rows = [row for row in rows if row.status == "error"]
    unsupported_rows = [row for row in rows if row.status == "unsupported"]
    if error_rows or unsupported_rows:
        raise BinanceImportError(
            f"Dosyada {len(error_rows)} hata ve {len(unsupported_rows)} desteklenmeyen satır "
            "var; düzeltilmeden içe aktarılamaz."
        )

    account_by_currency = body.get("account_by_currency") or {}
    try:
        normalized_account_map = {
            str(key).upper(): value for key, value in dict(account_by_currency).items()
        }
        account_id = int(normalized_account_map.get(CRYPTO_CURRENCY, 0))
    except (TypeError, ValueError) as exc:
        raise BinanceImportError("USD hesabı seçimi geçersiz.") from exc
    accounts = {account.id: account for account in portfolio_service.list_accounts(session)}
    account = accounts.get(account_id)
    if account is None:
        raise BinanceImportError(
            "Binance içe aktarma için hesap_by_currency['USD'] ile USD hesabı seçilmelidir."
        )
    if account.currency != CRYPTO_CURRENCY:
        raise BinanceImportError(
            f"Binance USD işlemleri için seçilen hesabın para birimi USD olmalıdır "
            f"(seçilen: {account.currency}); kur tahmin edilmez."
        )

    decisions = _parse_decisions(body.get("event_decisions") or [])
    _validate_event_decision_targets(decisions, events_by_id)
    valuations = _parse_valuations(body.get("valuations") or [])

    # Count eligible rows per coin/date for coin+date total_value ambiguity checks.
    coin_date_counts: Counter[tuple[str, str]] = Counter()
    for event in events:
        if event.get("overlap_status") == "already_imported":
            continue
        date_iso = binance_import._parse_iso_date(event.get("executed_at"))  # noqa: SLF001
        if not date_iso:
            continue
        if event["kind"] == "REWARD":
            coin = event.get("reward_coin") or event.get("coin")
            if coin:
                coin_date_counts[(str(coin).upper(), date_iso)] += 1
        elif event["kind"] == "SMALL_ASSET_EXCHANGE" and event.get("source_coin"):
            coin_date_counts[(str(event["source_coin"]).upper(), date_iso)] += 1
        elif event["kind"] == "SWAP" and event.get("out_coin"):
            coin_date_counts[(str(event["out_coin"]).upper(), date_iso)] += 1

    resolutions: dict[str, dict[str, Any]] = {}
    missing_decisions: list[str] = []
    missing_valuations: list[str] = []

    for event in events:
        event_group_id = event["event_group_id"]
        source_rows = list(event.get("source_rows", []))
        event_decisions = decisions.get(event_group_id, {})
        auto_action = event.get("auto_action")
        if auto_action in {"already_imported", "already_pending"}:
            resolutions[event_group_id] = {"action": auto_action}
            continue
        if event.get("overlap_status") == "already_imported":
            resolutions[event_group_id] = {"action": "already_imported"}
            continue
        if event.get("overlap_status") == "already_pending":
            resolutions[event_group_id] = {"action": "already_pending"}
            continue
        if any(decision["action"] == "skip" for decision in event_decisions.values()):
            resolutions[event_group_id] = {"action": "skip"}
            continue
        if event["kind"] == "DUAL_INVESTMENT_PENDING":
            pending_overlap = event.get("overlap_status")
            if (
                pending_overlap == "already_pending"
                or event.get("auto_action") == "already_pending"
            ):
                resolutions[event_group_id] = {"action": "already_pending"}
                continue
            if pending_overlap == "partial":
                resolutions[event_group_id] = {
                    "action": "pending",
                    "pending_status": binance_import.PENDING_EVENT_OVERLAP,
                    "reason": "event_overlap_decision_required",
                }
                continue
            resolutions[event_group_id] = {
                "action": "pending",
                "pending_status": str(
                    event.get("pending_status") or event.get("status")
                ),
                "reason": event.get("auto_reason"),
            }
            continue
        codes = list(event.get("decision_codes") or [])
        kind = event["kind"]
        executed_at = _event_datetime(event)
        date_iso = executed_at.date().isoformat()

        # Partial/conflicting event overlap becomes pending audit automatically;
        # an explicit user skip is already handled above.
        if event.get("overlap_status") == "partial":
            resolutions[event_group_id] = {
                "action": "pending",
                "pending_status": binance_import.PENDING_EVENT_OVERLAP,
                "reason": "event_overlap_decision_required",
            }
            continue

        if kind == "REWARD":
            row = rows_by_index[event["row_index"]]
            coin = (row.coin or "").upper()
            quantity = abs(row.change) if row.change is not None else ZERO
            entry, locator = _find_valuation(
                valuations,
                event_group_id=event_group_id,
                source_rows=source_rows,
                coin=coin,
                date_iso=date_iso,
            )
            if entry is not None:
                total, method = _valuation_amount(
                    entry,
                    locator=locator,
                    quantity=quantity,
                    coin_date_match_count=coin_date_counts.get((coin, date_iso), 0),
                    allow_zero_cost=True,
                    label=f"Ödül {coin} {date_iso}",
                )
                resolutions[event_group_id] = {
                    "action": "import",
                    "total_value": total,
                    "valuation_method": method,
                }
            elif event.get("valuation_status") == "verified_price" and event.get("total_value"):
                resolutions[event_group_id] = {
                    "action": "import",
                    "total_value": _to_decimal(event["total_value"], label="Ödül değeri"),
                    "valuation_method": "verified_price",
                }
            elif auto_action == "import" and event.get("auto_total_value"):
                resolutions[event_group_id] = {
                    "action": "import",
                    "total_value": _to_decimal(
                        event["auto_total_value"], label="Ödül değeri"
                    ),
                    "valuation_method": event.get("auto_valuation_method") or "verified_price",
                }
            else:
                resolutions[event_group_id] = {
                    "action": "pending",
                    "pending_status": str(
                        event.get("pending_status")
                        or binance_import.PENDING_REWARD_VALUATION
                    ),
                    "reason": event.get("auto_reason") or "reward_valuation_required",
                }
            continue

        if kind == "SMALL_ASSET_EXCHANGE":
            if "small_asset_pairing_ambiguous" in codes:
                resolutions[event_group_id] = {
                    "action": "pending",
                    "pending_status": binance_import.PENDING_SMALL_ASSET_PAIRING,
                    "reason": "small_asset_pairing_ambiguous",
                }
                continue
            if auto_action == "pending":
                resolutions[event_group_id] = {
                    "action": "pending",
                    "pending_status": str(
                        event.get("pending_status")
                        or binance_import.PENDING_SMALL_ASSET_INVENTORY
                    ),
                    "reason": event.get("auto_reason") or "source_inventory_due_pending_events",
                }
                continue
            source_coin = str(event.get("source_coin") or "").upper()
            source_qty = (
                _to_decimal(event["source_quantity"], label="Small Asset miktarı")
                if event.get("source_quantity")
                else None
            )
            entry, locator = _find_valuation(
                valuations,
                event_group_id=event_group_id,
                source_rows=source_rows,
                coin=source_coin,
                date_iso=date_iso,
            )
            if entry is not None:
                total, method = _valuation_amount(
                    entry,
                    locator=locator,
                    quantity=source_qty,
                    coin_date_match_count=coin_date_counts.get((source_coin, date_iso), 0),
                    allow_zero_cost=False,
                    label=f"Small Asset {source_coin}",
                )
                resolutions[event_group_id] = {
                    "action": "import",
                    "total_value": total,
                    "valuation_method": method,
                }
            elif event.get("valuation_status") == "verified_price" and event.get("total_value"):
                resolutions[event_group_id] = {
                    "action": "import",
                    "total_value": _to_decimal(event["total_value"], label="Small Asset değeri"),
                    "valuation_method": "verified_price",
                }
            else:
                resolutions[event_group_id] = {
                    "action": "import",
                    "total_value": None,
                    "valuation_method": None,
                }
            continue

        if kind in {"BUY", "SELL"}:
            if codes or event.get("status") != "classified":
                resolutions[event_group_id] = {
                    "action": "pending",
                    "pending_status": str(
                        event.get("pending_status")
                        or binance_import.PENDING_TRADE_INVENTORY
                    ),
                    "reason": event.get("auto_reason") or "trade_pairing_ambiguous",
                }
                continue
            if auto_action == "pending":
                resolutions[event_group_id] = {
                    "action": "pending",
                    "pending_status": str(
                        event.get("pending_status")
                        or binance_import.PENDING_TRADE_INVENTORY
                    ),
                    "reason": event.get("auto_reason") or "inventory_due_pending_events",
                }
                continue
            resolutions[event_group_id] = {"action": "import"}
            continue

        if kind == "SWAP":
            if auto_action == "import" and event.get("auto_total_value"):
                resolutions[event_group_id] = {
                    "action": "import",
                    "swap_mode": "single",
                    "total_value": _to_decimal(
                        event["auto_total_value"], label="Convert değeri"
                    ),
                    "valuation_method": event.get("auto_valuation_method")
                    or "verified_price",
                }
                continue
            if "convert_pairing_ambiguous" in codes:
                decision = event_decisions.get("convert_pairing_ambiguous")
                if decision is None:
                    resolutions[event_group_id] = {
                        "action": "pending",
                        "pending_status": str(
                            event.get("pending_status")
                            or binance_import.PENDING_CONVERT_PAIRING
                        ),
                        "reason": "convert_pairing_ambiguous",
                    }
                    continue
                pairs_raw = decision.get("pairs") or []
                pairs: list[dict[str, Any]] = []
                used: set[int] = set()
                valid = True
                for pair in pairs_raw:
                    out_index = int(pair["out_index"])
                    in_index = int(pair["in_index"])
                    if out_index in used or in_index in used:
                        valid = False
                        break
                    out_row = rows_by_index[out_index]
                    in_row = rows_by_index[in_index]
                    if (
                        out_row.change is None
                        or in_row.change is None
                        or out_row.change >= ZERO
                        or in_row.change <= ZERO
                    ):
                        valid = False
                        break
                    used.add(out_index)
                    used.add(in_index)
                    pairs.append(
                        {
                            "out_index": out_index,
                            "in_index": in_index,
                            "usd_value": _to_decimal(
                                pair.get("usd_value"), label="Convert USD değeri"
                            ),
                        }
                    )
                if not valid or sorted(used) != sorted(source_rows):
                    missing_decisions.append(
                        f"{event_group_id}:convert_pairing_ambiguous "
                        "(tüm bacaklar tek sefer eşleştirilmeli)"
                    )
                    continue
                resolutions[event_group_id] = {"action": "import", "pairs": pairs}
                continue
            if "convert_incomplete_group" in codes:
                resolutions[event_group_id] = {
                    "action": "pending",
                    "pending_status": str(
                        event.get("pending_status")
                        or binance_import.PENDING_CONVERT_INCOMPLETE
                    ),
                    "reason": "convert_incomplete_group",
                }
                continue
            if "convert_valuation_not_1to1" in codes:
                decision = event_decisions.get("convert_valuation_not_1to1")
                if decision is None:
                    if auto_action == "import" and event.get("auto_total_value"):
                        resolutions[event_group_id] = {
                            "action": "import",
                            "swap_mode": "single",
                            "total_value": _to_decimal(
                                event["auto_total_value"], label="Convert değeri"
                            ),
                            "valuation_method": event.get("auto_valuation_method")
                            or "verified_price",
                        }
                    else:
                        resolutions[event_group_id] = {
                            "action": "pending",
                            "pending_status": str(
                                event.get("pending_status")
                                or binance_import.PENDING_CONVERT_VALUATION
                            ),
                            "reason": "convert_valuation_not_1to1",
                        }
                    continue
                out_coin = str(event.get("out_coin") or "").upper()
                out_qty = (
                    _to_decimal(event["out_quantity"], label="Convert miktarı")
                    if event.get("out_quantity")
                    else None
                )
                total: Decimal | None = None
                method: str | None = None
                if decision.get("valuation") is not None:
                    total = _to_decimal(decision["valuation"], label="Convert değeri")
                    method = decision.get("valuation_method") or "manual_value"
                    if method not in {"manual_value", "verified_price"}:
                        raise BinanceImportError(
                            "Convert değerlemesi manual_value veya verified_price olmalıdır."
                        )
                    if total <= ZERO:
                        raise BinanceImportError("Convert değeri pozitif olmalıdır.")
                else:
                    entry, locator = _find_valuation(
                        valuations,
                        event_group_id=event_group_id,
                        source_rows=source_rows,
                        coin=out_coin,
                        date_iso=date_iso,
                    )
                    if entry is not None:
                        total, method = _valuation_amount(
                            entry,
                            locator=locator,
                            quantity=out_qty,
                            coin_date_match_count=coin_date_counts.get((out_coin, date_iso), 0),
                            allow_zero_cost=False,
                            label=f"Convert {out_coin}",
                        )
                if total is None or method is None:
                    missing_valuations.append(
                        f"Convert {out_coin} {date_iso} (olay {event_group_id})"
                    )
                    continue
                resolutions[event_group_id] = {
                    "action": "import",
                    "swap_mode": "single",
                    "total_value": total,
                    "valuation_method": method,
                }
                continue
            resolutions[event_group_id] = {
                "action": "pending",
                "pending_status": str(
                    event.get("pending_status") or binance_import.PENDING_CONVERT_PAIRING
                ),
                "reason": event.get("auto_reason") or "convert_decision_pending",
            }
            continue

        if kind == "TOKEN_MIGRATION":
            decision = event_decisions.get("token_migration_confirmation_required")
            if decision is None or decision["action"] != "confirm":
                resolutions[event_group_id] = {
                    "action": "pending",
                    "pending_status": str(
                        event.get("pending_status")
                        or binance_import.PENDING_TOKEN_MIGRATION
                    ),
                    "reason": "token_migration_confirmation_required",
                }
                continue
            if event.get("out_row_index") is None or event.get("in_row_index") is None:
                raise BinanceImportError(
                    "Eşleşmemiş token migration olayı onayla aktarılamaz; atlayın."
                )
            resolutions[event_group_id] = {"action": "import"}
            continue

        if kind == "ASSET_TRANSFER":
            decision = event_decisions.get("transfer_counterparty_decision_required")
            if decision is not None and decision["action"] == "confirm":
                resolutions[event_group_id] = {"action": "import"}
                continue
            if decision is None and auto_action == "import":
                resolutions[event_group_id] = {
                    "action": "import",
                    "external_source_account": event.get("external_transfer_source"),
                }
                continue
            resolutions[event_group_id] = {
                "action": "pending",
                "pending_status": str(
                    event.get("pending_status")
                    or binance_import.PENDING_THIRDPARTY_TRANSFER
                ),
                "reason": "transfer_counterparty_decision_required",
            }
            continue

        if kind == "INTERNAL_TRANSFER":
            if codes:
                resolutions[event_group_id] = {
                    "action": "pending",
                    "pending_status": str(
                        event.get("pending_status")
                        or binance_import.PENDING_INTERNAL_TRANSFER
                    ),
                    "reason": "spot_funding_pairing_ambiguous",
                }
                continue
            resolutions[event_group_id] = {"action": "skip"}
            continue

        raise BinanceImportError(f"Desteklenmeyen olay türü: {kind!r}")

    if missing_decisions or missing_valuations:
        parts: list[str] = []
        if missing_decisions:
            preview_items = ", ".join(missing_decisions[:5])
            suffix = (
                f" (+{len(missing_decisions) - 5} daha)"
                if len(missing_decisions) > 5
                else ""
            )
            parts.append(
                f"{len(missing_decisions)} kullanıcı kararı çözülmedi "
                f"({preview_items}{suffix})."
            )
        if missing_valuations:
            preview_items = ", ".join(missing_valuations[:5])
            suffix = (
                f" (+{len(missing_valuations) - 5} daha)"
                if len(missing_valuations) > 5
                else ""
            )
            parts.append(
                f"{len(missing_valuations)} ödül/dönüşüm değeri eksik; doğrulanmış fiyat "
                f"veya kullanıcı değerlemesi gerekli ({preview_items}{suffix})."
            )
        raise BinanceImportError("Aktarım engellendi: " + " ".join(parts))

    # Build transaction specs and audit rows. Synthetic OPENING_BALANCE
    # transactions are intentionally never generated; only source-backed,
    # verified events become ledger entries.
    specs: list[dict[str, Any]] = []
    row_spec_key: dict[int, int] = {}
    for event in events:
        event_group_id = event["event_group_id"]
        resolution = resolutions.get(event_group_id, {"action": "already_imported"})
        event_specs = _build_specs_for_event(
            event,
            resolution=resolution,
            file_hash=file_hash,
            rows_by_index=rows_by_index,
        )
        for spec in event_specs:
            spec_id = len(specs)
            specs.append(spec)
            for index in spec["source_indexes"]:
                if index in row_spec_key:
                    raise BinanceImportError(
                        f"Kaynak satır {index} birden fazla işleme bağlanıyor."
                    )
                row_spec_key[index] = spec_id

    claimed_rows = {index for event in events for index in event.get("source_rows", [])}
    for row in rows:
        if row.status in {"error", "unsupported"}:
            continue
        if row.index in claimed_rows or row.status == "internal_no_ledger":
            continue
        raise BinanceImportError(
            f"Kaynak satır {row.index} hiçbir olay/işlem planına bağlanamadı."
        )

    pending_row_resolution: dict[int, tuple[str, str]] = {}
    pending_candidate_event_ids: set[str] = set()
    for event in events:
        resolution = resolutions.get(event["event_group_id"], {})
        action = resolution.get("action")
        rows_ids = list(event.get("source_rows", []))
        if action == "pending":
            pending_candidate_event_ids.add(event["event_group_id"])
            pending_status = str(
                resolution.get("pending_status")
                or event.get("pending_status")
                or event.get("status")
                or binance_import.PENDING_UNRESOLVED_STATUS
            )
            new_rows_raw = event.get("new_source_rows")
            new_pending_rows = (
                {int(index) for index in new_rows_raw}
                if new_rows_raw is not None
                else set(rows_ids)
            )
            for index in rows_ids:
                if index in new_pending_rows:
                    pending_row_resolution[index] = ("pending", pending_status)
                else:
                    pending_row_resolution[index] = ("already_imported", "already_imported")
        elif action in {"already_pending", "already_imported"}:
            for index in rows_ids:
                pending_row_resolution[index] = ("already_imported", "already_imported")
        elif action == "skip":
            matched = {int(value) for value in event.get("overlap_matched_rows", [])}
            for index in rows_ids:
                if index in matched:
                    pending_row_resolution[index] = ("already_imported", "already_imported")
                else:
                    pending_row_resolution[index] = ("skipped", "skipped")
    for opening in plan.get("opening_balances", ()):
        if opening.get("action") == "pending":
            pending_candidate_event_ids.add(f"opening-{opening['coin']}")

    # Audit coverage for every source row; raw remark/user/wallet refs excluded.
    source_rows: list[dict[str, Any]] = []
    final_status: dict[int, str] = {}
    for row in rows:
        base = row_audit_fields(row)
        if row.index in row_spec_key:
            action = "imported"
            status = "imported"
        elif row.index in pending_row_resolution:
            action, status = pending_row_resolution[row.index]
        elif row.status == "error":
            action = "error"
            status = "error"
        elif row.status == "unsupported":
            action = "unsupported"
            status = "unsupported"
        elif row.overlap_status == "exact":
            action = "already_imported"
            status = "already_imported"
        else:
            action = "skipped"
            status = "skipped"
        final_status[row.index] = status
        base["status"] = status
        base["action"] = action
        base["transaction_id"] = None
        source_rows.append(base)

    imported_count = sum(1 for item in source_rows if item["action"] == "imported")
    already_imported_count = sum(
        1 for item in source_rows if item["action"] == "already_imported"
    )
    skipped_rows_count = sum(1 for item in source_rows if item["action"] == "skipped")
    pending_count = sum(1 for item in source_rows if item["action"] == "pending")
    batch_status = "partial" if pending_count else "committed"

    needed_coins = {
        coin
        for spec in specs
        for coin in (
            spec["primary_coin"],
            spec.get("secondary_coin"),
            spec.get("fee_coin"),
        )
        if coin
    }

    # Persist everything atomically inside a savepoint owned by the caller's transaction.
    with session.begin_nested():
        instrument_ids = _ensure_crypto_instruments(session, needed_coins)
        candidates = []
        by_type: dict[str, int] = {}
        for spec in specs:
            payload = _build_transaction_input(
                spec,
                account_id=account.id,
                instrument_ids=instrument_ids,
            )
            by_type[payload.transaction_type] = by_type.get(payload.transaction_type, 0) + 1
            if spec["source_indexes"]:
                primary_source = spec["source_indexes"][0]
                related = tuple(
                    index for index in spec["source_indexes"] if index != primary_source
                )
            else:
                primary_source = int(spec.get("synthetic_source_index", 0))
                related = ()
            candidates.append(
                portfolio_bulk.BulkTransactionCandidate(
                    source_index=primary_source,
                    payload=payload,
                    # Distinct source rows are preserved individually; duplicate
                    # safety is enforced by file-hash/overlap audit above.
                    allow_duplicate=True,
                    related_source_indexes=related,
                )
            )
        candidate_matches = tuple(
            item
            for item in plan.get("candidate_matches", ())
            if item.get("event_group_id") in pending_candidate_event_ids
        )
        batch_summary = {
            "plan_hash": plan["plan_hash"],
            "plan_version": "binance-plan-v1",
            "total_rows": len(rows),
            "imported_source_rows": imported_count,
            "already_imported_rows": already_imported_count,
            "skipped_rows": skipped_rows_count,
            "pending_rows": pending_count,
            "pending_summary": plan.get("pending_summary", {}),
            "auto_pending_summary": plan.get("auto_pending_summary", {}),
            "opening_balances": [
                {
                    key: opening.get(key)
                    for key in ("coin", "quantity", "status", "action", "reason", "executed_at")
                }
                for opening in plan.get("opening_balances", ())
            ],
            "candidate_match_count": len(candidate_matches),
            "created_transactions": len(candidates),
            "by_type": dict(sorted(by_type.items())),
            "overlap": plan["overlap"],
        }
        bulk_plan = portfolio_bulk.BulkImportPlan(
            broker="BINANCE",
            format_type=binance_import.BINANCE_FORMAT_TYPE,
            file_hash=file_hash,
            file_name=file_name,
            file_size=file_size,
            total_rows=len(rows),
            skipped_count=already_imported_count + skipped_rows_count,
            summary=batch_summary,
            candidates=tuple(candidates),
            source_rows=tuple(source_rows),
            pending_count=pending_count,
            batch_status=batch_status,
            candidate_matches=candidate_matches,
        )
        result = portfolio_bulk.commit_import_plan(session, bulk_plan)

    overview = portfolio_service.build_portfolio_overview(session, CRYPTO_CURRENCY)
    created_ids = list(result.created_ids)
    return {
        "file_hash": file_hash,
        "created_count": len(created_ids),
        "created_ids": created_ids,
        "by_type": by_type,
        "overview": overview,
        "plan_hash": plan["plan_hash"],
        "batch_id": result.batch.id,
        "batch_status": batch_status,
        "imported_source_rows": imported_count,
        "already_imported_count": already_imported_count,
        "skipped_rows": skipped_rows_count,
        "pending_count": pending_count,
        "pending_source_rows": pending_count,
        "candidate_matches_count": len(candidate_matches),
        "audit_row_count": len(source_rows),
    }
