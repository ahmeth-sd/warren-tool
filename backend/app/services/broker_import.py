"""Broker statement import (M8.1): IBKR Activity Statement / Flex Query CSV.

The uploaded file is treated as untrusted input: it is size/row limited,
parsed in memory only, never persisted and never logged. Parsing produces
normalized candidate rows; nothing reaches the ledger until the user
explicitly confirms a commit, which re-parses the same file (file hash must
match the preview) and creates transactions atomically through the existing
M8 portfolio service (WAC replay + SHA-256 fingerprint duplicate guard).

No new migration: import traceability is carried by the existing
``note`` field (``IBKR import <hash8>``) plus the commit response.
"""

from __future__ import annotations

import contextlib
import csv
import hashlib
import io
import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy.orm import Session

from app.portfolio_constants import SUPPORTED_CURRENCIES
from app.services import import_audit
from app.services import portfolio as portfolio_service
from app.services.portfolio import (
    PortfolioConflictError,
    PortfolioValidationError,
    TransactionInput,
)
from app.services.portfolio_calculator import (
    AssetKey,
    LedgerAccount,
    LedgerTransaction,
    calculate_ledger,
)

MAX_IMPORT_BYTES = 10_000_000
MAX_IMPORT_ROWS = 50_000
MAX_RAW_VALUE_CHARS = 200

ZERO = Decimal("0")
ONE = Decimal("1")

SUPPORTED_TRADE_CATEGORIES = {"STOCKS", "ETF", ""}
CASH_SECTIONS = {
    "DEPOSITS & WITHDRAWALS": "cash",
    "DIVIDENDS": "dividend",
    "PAYMENT IN LIEU OF SECURITIES": "dividend",
    "INTEREST": "interest",
    "WITHHOLDING TAX": "withholding",
}
ROW_SECTIONS = {
    "TRADES",
    "CURRENCYTRADES",
    "FEES",
    "OTHER FEES",
    "TRANSFERS",
    *CASH_SECTIONS.keys(),
}


class BrokerImportError(PortfolioValidationError):
    """Import file level error (unrecognized format, limits, hash mismatch)."""


@dataclass
class ParsedRow:
    index: int
    section: str
    transaction_type: str | None
    executed_at: datetime | None
    quantity: Decimal | None
    unit_price: Decimal | None
    fee: Decimal = ZERO
    currency: str | None = None
    fx_rate_file: Decimal | None = None
    symbol: str | None = None
    description: str | None = None
    cash_amount: Decimal | None = None
    ibkr_realized_pl: Decimal | None = None
    instrument_id: int | None = None
    # Forex (Trades/Forex) two-leg representation as a single TRANSFER:
    transfer_source_currency: str | None = None
    transfer_dest_currency: str | None = None
    fee_currency: str | None = None
    proceeds: Decimal | None = None
    status: str = "ready"  # ready | error | unsupported
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    raw: dict[str, str] = field(default_factory=dict)


@dataclass
class ParsedFile:
    broker: str
    format_type: str  # activity_statement | flex
    base_currency: str | None
    rows: list[ParsedRow]
    open_positions: list[dict] = field(default_factory=list)
    file_warnings: list[str] = field(default_factory=list)
    cash_ending: dict[str, Decimal] = field(default_factory=dict)
    instrument_info: list[dict] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Low level parsing helpers
# ---------------------------------------------------------------------------


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252")


def _sniff_delimiter(text: str) -> str:
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        return dialect.delimiter
    except csv.Error:
        return ";" if sample.count(";") > sample.count(",") else ","


_FORMULA_PREFIXES = ("=", "+", "@")


def parse_decimal(value: str | None) -> Decimal | None:
    """Parse US/European broker numbers; formula-like cells are rejected."""
    if value is None:
        return None
    text = value.strip().strip('"')
    if not text:
        return None
    if text.startswith(_FORMULA_PREFIXES):
        raise InvalidOperation(f"formül benzeri hücre reddedildi: {text[:20]!r}")
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1]
    text = re.sub(r"[$€£\s]", "", text)
    if not text or text in {"-", "--"}:
        return None
    has_dot, has_comma = "." in text, "," in text
    if has_dot and has_comma:
        # Son ayıraç ondalık ayıracıdır.
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif has_comma:
        if re.fullmatch(r"-?\d{1,3}(,\d{3})+", text):
            text = text.replace(",", "")
        else:
            text = text.replace(",", ".")
    result = Decimal(text)
    return -result if negative else result


_DATE_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d",
    "%m-%d-%Y %H:%M:%S",
    "%m/%d/%Y %H:%M:%S",
    "%m/%d/%Y",
    "%d.%m.%Y %H:%M:%S",
    "%d.%m.%Y",
    "%Y%m%d %H%M%S",
    "%Y%m%d",
)


def parse_datetime(value: str | None) -> datetime | None:
    if value is None:
        return None
    text = value.strip().strip('"')
    if not text:
        return None
    if text.startswith(_FORMULA_PREFIXES):
        raise InvalidOperation("formül benzeri hücre reddedildi")
    # IBKR Date/Time: "2026-06-18, 04:58:26" (virgül ayraçlı tek alan)
    text = re.sub(r"(?<=\d),\s+(?=\d{2}:)", " ", text)
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    # Flex tradeDate bazen "2026-01-05;10:30:00" seklinde iki sutuna bolunur;
    # burada birlesik deger gelirse ayraci normalize et.
    normalized = text.replace(";", " ").strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(normalized, fmt)
        except ValueError:
            continue
    return None


def _clean(value: str | None) -> str:
    return (value or "").strip().strip('"')


def _raw_dict(values: dict[str, str]) -> dict[str, str]:
    return {k: v[:MAX_RAW_VALUE_CHARS] for k, v in values.items()}


def _decimal_field(row: ParsedRow, values: dict[str, str], *keys: str) -> Decimal | None:
    for key in keys:
        raw = values.get(key)
        if raw is not None and _clean(raw):
            try:
                return parse_decimal(raw)
            except (InvalidOperation, ValueError) as exc:
                row.errors.append(f"{key} sayı olarak okunamadı ({exc}).")
                return None
    return None


def _datetime_field(row: ParsedRow, values: dict[str, str], *keys: str) -> datetime | None:
    for key in keys:
        raw = values.get(key)
        if raw is not None and _clean(raw):
            try:
                parsed = parse_datetime(raw)
            except (InvalidOperation, ValueError) as exc:
                row.errors.append(f"{key} tarih olarak okunamadı ({exc}).")
                return None
            if parsed is None:
                row.errors.append(f"{key} tarih biçimi tanınmadı: {_clean(raw)[:30]!r}.")
            return parsed
    row.errors.append("İşlem tarihi eksik.")
    return None


def _currency_field(values: dict[str, str], *keys: str) -> str | None:
    for key in keys:
        raw = _clean(values.get(key))
        if raw:
            upper = raw.upper()
            return upper if upper in SUPPORTED_CURRENCIES else upper
    return None


# ---------------------------------------------------------------------------
# Row mapping
# ---------------------------------------------------------------------------


def _q8(value: Decimal) -> Decimal:
    """Ledger money/quantity scale is 8 decimals; broker files may carry more."""
    return value.quantize(Decimal("1e-8"), rounding=ROUND_HALF_UP)


def _q10(value: Decimal) -> Decimal:
    return value.quantize(Decimal("1e-10"), rounding=ROUND_HALF_UP)


def _map_trade(row: ParsedRow, values: dict[str, str], *, fx_key: str | None = None) -> None:
    quantity = _decimal_field(row, values, "Quantity", "quantity")
    price = _decimal_field(row, values, "T. Price", "tradePrice", "Trade Price")
    commission = _decimal_field(row, values, "Comm/Fee", "Commissions", "commission", "Commission")
    realized = _decimal_field(row, values, "Realized P/L", "realizedPL", "Realized PL")
    category = _clean(values.get("Asset Category") or values.get("assetCategory")).upper()
    if category and category not in SUPPORTED_TRADE_CATEGORIES:
        row.status = "unsupported"
        row.errors.append(
            f"Desteklenmeyen varlık kategorisi ({category}); manuel inceleme kuyruğuna alındı."
        )
        return
    row.symbol = _clean(values.get("Symbol") or values.get("symbol")) or None
    row.description = _clean(values.get("Description") or values.get("description")) or None
    row.currency = _currency_field(values, "Currency", "currency")
    row.executed_at = _datetime_field(row, values, "Date/Time", "tradeDate", "dateTime")
    if quantity is None or quantity == ZERO:
        row.errors.append("Miktar eksik veya sıfır.")
    if price is None or price <= ZERO:
        row.errors.append("Birim fiyat eksik veya pozitif değil.")
    if row.currency is None:
        row.errors.append("Para birimi eksik.")
    elif row.currency not in SUPPORTED_CURRENCIES:
        row.errors.append(f"Desteklenmeyen para birimi: {row.currency}.")
    if row.errors:
        row.status = "error"
        return
    assert quantity is not None and price is not None
    row.transaction_type = "BUY" if quantity > ZERO else "SELL"
    row.quantity = _q8(abs(quantity))
    row.unit_price = _q8(price)
    row.fee = _q8(abs(commission)) if commission is not None else ZERO
    row.ibkr_realized_pl = realized
    # IBKR Basis dogrulamasi (BUY): Basis ≈ |Proceeds| + |Comm/Fee|
    proceeds = _decimal_field(row, values, "Proceeds", "proceeds")
    basis = _decimal_field(row, values, "Basis")
    row.proceeds = proceeds
    if (
        row.transaction_type == "BUY"
        and basis is not None
        and proceeds is not None
        and abs(basis - (abs(proceeds) + row.fee)) > Decimal("0.01")
    ):
        row.warnings.append(
            "Basis tutarı, |Proceeds| + komisyon toplamıyla uyuşmuyor; "
            "IBKR'nin raporladığı değer önizlemede ham satırda korunur."
        )
    if fx_key:
        raw_fx = _decimal_field(row, values, fx_key)
        row.fx_rate_file = _q10(raw_fx) if raw_fx is not None else None


def _map_forex(row: ParsedRow, values: dict[str, str]) -> None:
    """Map a Trades/Forex row to a single two-leg TRANSFER candidate.

    Verified against a real IBKR statement (USD.TRY): Symbol is BASE.QUOTE,
    Quantity is the signed BASE amount (positive = buy BASE), Proceeds is the
    signed QUOTE amount (negative when buying BASE with QUOTE), T. Price is
    QUOTE per BASE. Sums reconcile exactly with Cash Report TRY/USD totals.
    Commission (``Comm in USD`` etc.) becomes a separate FEE row at commit.
    """
    symbol = (_clean(values.get("Symbol") or values.get("symbol")) or "").upper()
    parts = symbol.split(".")
    row.symbol = symbol or None
    row.description = _clean(values.get("Description") or values.get("description")) or None
    if (
        len(parts) != 2
        or parts[0] not in SUPPORTED_CURRENCIES
        or parts[1] not in SUPPORTED_CURRENCIES
    ):
        _unsupported(
            row,
            "Forex çifti (BASE.QUOTE) tanınmadı veya desteklenmeyen para birimi içeriyor; "
            "otomatik aktarılmadı.",
        )
        return
    base_ccy, quote_ccy = parts
    quantity = _decimal_field(row, values, "Quantity", "quantity")
    proceeds = _decimal_field(row, values, "Proceeds", "proceeds")
    price = _decimal_field(row, values, "T. Price", "tradePrice", "Trade Price")
    commission = _decimal_field(
        row,
        values,
        "Comm in USD",
        "Comm in EUR",
        "Comm in TRY",
        "Comm/Fee",
        "Commissions",
        "commission",
    )
    row.executed_at = _datetime_field(row, values, "Date/Time", "tradeDate")
    row.proceeds = proceeds
    code = _clean(values.get("Code") or values.get("code"))
    if quantity is None or quantity == ZERO or proceeds is None or proceeds == ZERO:
        row.errors.append("Forex miktarı/tutarı eksik veya sıfır.")
    if price is not None and quantity is not None and proceeds is not None:
        expected = abs(quantity * price)
        if expected > ZERO and abs(abs(proceeds) - expected) / expected > Decimal("0.01"):
            row.errors.append("Forex Proceeds tutarı Quantity × T. Price ile uyuşmuyor.")
    if row.errors:
        row.status = "error"
        return
    assert quantity is not None and proceeds is not None
    if quantity > ZERO:
        # Buy BASE paying QUOTE: TRANSFER quote -> base.
        source_ccy, dest_ccy = quote_ccy, base_ccy
        source_amount = abs(proceeds)
        dest_amount = abs(quantity)
    else:
        # Sell BASE receiving QUOTE: TRANSFER base -> quote.
        source_ccy, dest_ccy = base_ccy, quote_ccy
        source_amount = abs(quantity)
        dest_amount = abs(proceeds)
    row.transaction_type = "TRANSFER"
    row.transfer_source_currency = source_ccy
    row.transfer_dest_currency = dest_ccy
    row.currency = source_ccy
    row.quantity = _q8(source_amount)
    row.unit_price = ONE
    row.fx_rate_file = _q10(dest_amount / source_amount) if source_amount else None
    row.fee = _q8(abs(commission)) if commission is not None else ZERO
    # Fee currency: explicit "Comm in <CCY>" column wins, else BASE of the pair.
    fee_ccy = base_ccy
    for key in values:
        match = re.match(r"Comm in ([A-Z]{3})", key)
        if match and match.group(1) in SUPPORTED_CURRENCIES:
            fee_ccy = match.group(1)
            break
    row.fee_currency = fee_ccy
    if code == "AFx":
        row.warnings.append(
            "Otomatik FX dönüşümü (AFx): tek ekonomik olay olarak TRANSFER temsil edilir; "
            "komisyon ayrı FEE satırı olarak aktarılır."
        )
    elif row.fee > ZERO:
        row.warnings.append("Forex komisyonu ayrı bir FEE işlemi olarak aktarılır.")


def _map_cash(row: ParsedRow, values: dict[str, str], kind: str) -> None:
    amount = _decimal_field(row, values, "Amount", "amount")
    row.description = (
        _clean(values.get("Description") or values.get("description") or values.get("Notes"))
        or None
    )
    row.currency = _currency_field(values, "Currency", "currency")
    row.executed_at = _datetime_field(
        row, values, "Date", "Settle Date", "settleDate", "tradeDate", "Date/Time"
    )
    if amount is None or amount == ZERO:
        row.errors.append("Tutar eksik veya sıfır.")
    if row.currency is None:
        row.errors.append("Para birimi eksik.")
    elif row.currency not in SUPPORTED_CURRENCIES:
        row.errors.append(f"Desteklenmeyen para birimi: {row.currency}.")
    if row.errors:
        row.status = "error"
        return
    assert amount is not None
    row.cash_amount = amount
    row.quantity = _q8(abs(amount))
    row.unit_price = ONE
    if kind == "cash":
        row.transaction_type = "DEPOSIT" if amount > ZERO else "WITHDRAWAL"
    elif kind == "withholding":
        row.transaction_type = "FEE"
        row.warnings.append("Stopaj/vergi IBKR tarafından ayrı raporlandı; ücret olarak aktarılır.")
    elif kind == "interest":
        row.transaction_type = "DIVIDEND"
        row.warnings.append("IBKR faiz geliri temettü (gelir) olarak aktarılır.")
    else:
        row.transaction_type = "DIVIDEND"
        if row.symbol is None and row.description:
            match = re.match(r"([A-Za-z0-9.\-_]{1,16})\s*\(", row.description)
            if match:
                row.symbol = match.group(1).upper()
        if amount < ZERO:
            row.warnings.append("Negatif temettü tutarı; işaret korunur.")


def _unsupported(row: ParsedRow, reason: str) -> None:
    row.status = "unsupported"
    row.errors.append(reason)


# ---------------------------------------------------------------------------
# Format parsers
# ---------------------------------------------------------------------------


def _parse_activity_statement(records: list[list[str]]) -> ParsedFile:
    parsed = ParsedFile(
        broker="Interactive Brokers", format_type="activity_statement", base_currency=None, rows=[]
    )
    headers: dict[str, list[str]] = {}
    index = 0
    for fields in records:
        if len(fields) < 2:
            continue
        section = _clean(fields[0])
        marker = _clean(fields[1])
        if not section:
            continue
        if marker == "Header":
            headers[section.lower()] = [_clean(c) for c in fields[2:]]
            continue
        if marker != "Data":
            continue
        columns = headers.get(section.lower())
        if columns is None:
            parsed.file_warnings.append(
                f"'{section}' bölümü için başlık satırı bulunamadı; satırlar atlandı."
            )
            continue
        values = {
            columns[i]: fields[2 + i] if 2 + i < len(fields) else "" for i in range(len(columns))
        }
        upper_section = section.upper()
        if upper_section in {"STATEMENT", "ACCOUNT INFORMATION"}:
            name = _clean(values.get("Field Name") or values.get("Name"))
            value = _clean(values.get("Field Value") or values.get("Value"))
            if name.lower() in {"basecurrency", "base currency"} and value:
                parsed.base_currency = value.upper()
            continue
        if upper_section in {"OPEN POSITION", "OPEN POSITIONS"}:
            qty = parse_decimal(values.get("Quantity")) if values.get("Quantity") else None
            parsed.open_positions.append(
                {
                    "symbol": _clean(values.get("Symbol")) or None,
                    "quantity": str(qty) if qty is not None else None,
                    "currency": _clean(values.get("Currency")) or None,
                    "cost_price": _clean(values.get("Cost Price")),
                    "cost_basis": _clean(values.get("Cost Basis")),
                    "close_price": _clean(values.get("Close Price")),
                    "unrealized_pl": _clean(values.get("Unrealized P/L")),
                }
            )
            continue
        if upper_section == "CASH REPORT":
            label = _clean(values.get("Currency Summary"))
            currency = _clean(values.get("Currency"))
            total = _clean(values.get("Total"))
            if (
                label == "Ending Cash"
                and currency
                and currency != "Base Currency Summary"
                and total
            ):
                with contextlib.suppress(InvalidOperation, ValueError):
                    parsed.cash_ending[currency.upper()] = parse_decimal(total) or ZERO
            continue
        if upper_section == "FINANCIAL INSTRUMENT INFORMATION":
            parsed.instrument_info.append(
                {
                    "symbol": _clean(values.get("Symbol")) or None,
                    "description": _clean(values.get("Description")) or None,
                    "security_id": _clean(values.get("Security ID")) or None,
                    "conid": _clean(values.get("Conid")) or None,
                    "listing_exch": _clean(values.get("Listing Exch")) or None,
                    "type": _clean(values.get("Type")) or None,
                    "asset_category": _clean(values.get("Asset Category")) or None,
                }
            )
            continue
        if upper_section not in ROW_SECTIONS:
            # NAV/Cash summaries, accruals, Codes, performance sections etc.
            # are not transaction sources (accrual change would double-count
            # dividends); they are ignored for ledger rows.
            continue
        if upper_section in CASH_SECTIONS and _clean(values.get("Currency")).lower().startswith(
            "total"
        ):
            continue  # "Total" / "Total in USD" marker rows are not transactions
        index += 1
        row = ParsedRow(
            index=index,
            section=section,
            transaction_type=None,
            executed_at=None,
            quantity=None,
            unit_price=None,
            raw=_raw_dict(values),
        )
        if upper_section == "TRADES":
            category = _clean(values.get("Asset Category")).upper()
            if category == "FOREX":
                _map_forex(row, values)
            else:
                _map_trade(row, values)
        elif upper_section == "CURRENCYTRADES":
            _unsupported(
                row,
                "Ayrı CurrencyTrades bölümü desteklenmiyor; gerçek Activity Statement "
                "dosyalarında Forex satırları Trades bölümünde gelir ve TRANSFER olarak "
                "aktarılır.",
            )
        elif upper_section in CASH_SECTIONS:
            _map_cash(row, values, CASH_SECTIONS[upper_section])
        elif upper_section in {"FEES", "OTHER FEES"}:
            _unsupported(
                row,
                "Ayrı ücret bölümü satırı; trade komisyonlarıyla çift sayımı önlemek için "
                "otomatik aktarılmadı.",
            )
        elif upper_section == "TRANSFERS":
            _unsupported(
                row, "Menajer/kıymet transferleri desteklenmiyor; manuel inceleme kuyruğunda."
            )
        row.symbol = row.symbol or (_clean(values.get("Symbol")) or None)
        if row.status != "unsupported" and row.errors:
            row.status = "error"
        parsed.rows.append(row)
    return parsed


def _flex_key(column: str) -> str:
    return re.sub(r"[^a-z0-9]", "", column.lower())


def _parse_flex(records: list[list[str]], delimiter: str | None) -> ParsedFile | None:
    header_row = next((r for r in records if any(_clean(c) for c in r)), None)
    if header_row is None:
        return None
    keys = [_flex_key(c) for c in header_row]
    is_trade = (
        "quantity" in keys and "symbol" in keys and ("tradeprice" in keys or "tradedate" in keys)
    )
    is_cash = "amount" in keys and "type" in keys
    if not is_trade and not is_cash:
        return None
    parsed = ParsedFile(
        broker="Interactive Brokers",
        format_type="flex",
        base_currency=None,
        rows=[],
    )
    colmap = {key: [_clean(c) or key for c in header_row][i] for i, key in enumerate(keys)}
    if "currencyprimary" in keys:
        # base currency sütunu varsa ilk veri satırından alınır (aşağıda doldurulur)
        pass
    for fields in records:
        if fields is header_row or not any(_clean(c) for c in fields):
            continue
        values = {colmap[key]: fields[i] if i < len(fields) else "" for i, key in enumerate(keys)}
        index = len(parsed.rows) + 1
        row = ParsedRow(
            index=index,
            section="Flex Trades" if is_trade else "Flex Cash",
            transaction_type=None,
            executed_at=None,
            quantity=None,
            unit_price=None,
            raw=_raw_dict(values),
        )
        if is_trade:
            category = _clean(values.get("assetCategory") or values.get("Asset Category")).upper()
            if category == "FOREX":
                _map_forex(row, values)
            else:
                _map_trade(row, values, fx_key="fxRateOfTrade")
                if row.fx_rate_file is not None:
                    row.warnings.append(
                        "Dosyadaki fxRateOfTrade bilgisi önizlemede gösterilir; "
                        "aktarımda hesap para birimiyle uyumu doğrulanır."
                    )
        else:
            type_text = _clean(values.get("type") or values.get("Type")).lower()
            if "withholding" in type_text or "tax" in type_text:
                kind = "withholding"
            elif "interest" in type_text:
                kind = "interest"
            elif "dividend" in type_text or "payment in lieu" in type_text:
                kind = "dividend"
            elif "deposit" in type_text or "withdraw" in type_text:
                kind = "cash"
            else:
                kind = "cash"
                row.warnings.append(
                    f"Bilinmeyen nakit tipi ({type_text}); tutar işaretine göre aktarılır."
                )
            _map_cash(row, values, kind)
            row.symbol = row.symbol or (
                _clean(values.get("symbol") or values.get("Symbol")) or None
            )
        if row.status != "unsupported" and row.errors:
            row.status = "error"
        parsed.rows.append(row)
    _ = delimiter
    return parsed


def parse_broker_csv(data: bytes) -> tuple[ParsedFile, str]:
    """Parse uploaded bytes; returns (parsed file, sha256 hex of raw bytes)."""
    if len(data) > MAX_IMPORT_BYTES:
        raise BrokerImportError(
            f"Dosya boyutu en fazla {MAX_IMPORT_BYTES // 1_000_000} MB olabilir."
        )
    file_hash = hashlib.sha256(data).hexdigest()
    text = _decode(data)
    if not text.strip():
        raise BrokerImportError("Dosya boş görünüyor.")
    delimiter = _sniff_delimiter(text)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    records = [r for r in reader if any(_clean(c) for c in r)]
    if len(records) > MAX_IMPORT_ROWS:
        raise BrokerImportError(f"Satır sayısı en fazla {MAX_IMPORT_ROWS} olabilir.")
    if not records:
        raise BrokerImportError("CSV içinde okunabilir satır bulunamadı.")
    # Activity Statement: ilk sütunlar bölüm adı + Header/Data işaretçisi taşır.
    first = [_clean(c) for c in records[0]]
    if len(first) >= 2 and first[1].lower() in {"header", "data"}:
        parsed = _parse_activity_statement(records)
    else:
        parsed = _parse_flex(records, delimiter)
        if parsed is None:
            raise BrokerImportError(
                "Dosya formatı tanınmadı. IBKR Activity Statement veya "
                "Activity Flex Query CSV bekleniyor."
            )
    if not parsed.rows and not parsed.open_positions:
        raise BrokerImportError(
            "Dosyada aktarılabilir işlem satırı bulunamadı "
            "(format tanınsa da bölümler boş olabilir)."
        )
    return parsed, file_hash


# ---------------------------------------------------------------------------
# Preview enrichment + simulation
# ---------------------------------------------------------------------------


def _existing_signature(tx_type, executed_at, quantity, unit_price, fee, currency, instrument_id):
    return (tx_type, executed_at, quantity, unit_price, fee, currency, instrument_id)


def _simulate(
    session: Session, parsed: ParsedFile, candidates: list[ParsedRow]
) -> tuple[dict | None, str | None]:
    """Best-effort chronological estimate with virtual accounts per currency."""
    try:
        accounts = {
            a.id: LedgerAccount(id=a.id, currency=a.currency)
            for a in portfolio_service.list_accounts(session)
        }
        transactions: list[LedgerTransaction] = []
        for tx in portfolio_service.list_transactions(session, limit=1000):
            transactions.append(
                LedgerTransaction(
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
            )
        virtual: dict[str, int] = {}

        def virtual_account(currency: str) -> int:
            if currency not in virtual:
                vid = 900_000 + len(virtual)
                virtual[currency] = vid
                accounts[vid] = LedgerAccount(id=vid, currency=currency)
            return virtual[currency]

        for row in candidates:
            currency = row.currency or parsed.base_currency or "USD"
            if row.transaction_type == "TRANSFER" and row.transfer_dest_currency:
                source_id = virtual_account(row.transfer_source_currency or currency)
                transactions.append(
                    LedgerTransaction(
                        id=None,
                        account_id=source_id,
                        transaction_type="TRANSFER",
                        executed_at=row.executed_at or datetime.min,
                        quantity=row.quantity or ZERO,
                        unit_price=ONE,
                        fee=ZERO,
                        currency=row.transfer_source_currency or currency,
                        fx_rate=row.fx_rate_file or ONE,
                        transfer_account_id=virtual_account(row.transfer_dest_currency),
                    )
                )
                if row.fee > ZERO and row.fee_currency:
                    transactions.append(
                        LedgerTransaction(
                            id=None,
                            account_id=virtual_account(row.fee_currency),
                            transaction_type="FEE",
                            executed_at=row.executed_at or datetime.min,
                            quantity=row.fee,
                            unit_price=ONE,
                            fee=ZERO,
                            currency=row.fee_currency,
                            fx_rate=ONE,
                        )
                    )
                continue
            transactions.append(
                LedgerTransaction(
                    id=None,
                    account_id=virtual_account(currency),
                    transaction_type=row.transaction_type or "",
                    executed_at=row.executed_at or datetime.min,
                    quantity=row.quantity or ZERO,
                    unit_price=row.unit_price or ZERO,
                    fee=row.fee,
                    currency=currency,
                    fx_rate=ONE,
                    instrument_id=row.instrument_id,
                )
            )
        asset_currencies: dict[AssetKey, str] = {}
        instruments = portfolio_service._load_instruments(session)  # noqa: SLF001
        for inst in instruments.values():
            asset_currencies[AssetKey("instrument", inst.id)] = inst.currency
        result = calculate_ledger(accounts, transactions, asset_currencies)
        positions = {}
        realized_by_symbol: dict[str, Decimal] = {}
        for (asset, _account_id), state in result.asset_states.items():
            if asset.kind != "instrument":
                continue
            inst = instruments.get(asset.id)
            if inst is None:
                continue
            entry = positions.setdefault(
                inst.symbol,
                {"symbol": inst.symbol, "quantity": ZERO, "avg_cost": ZERO, "cost_basis": ZERO},
            )
            entry["quantity"] += state.quantity
            entry["cost_basis"] += state.cost_basis_asset
            realized_by_symbol[inst.symbol] = (
                realized_by_symbol.get(inst.symbol, ZERO) + state.realized_pnl_asset
            )
        for entry in positions.values():
            qty = entry["quantity"]
            entry["avg_cost"] = (entry["cost_basis"] / qty) if qty else ZERO
            entry["quantity"] = str(qty)
            entry["avg_cost"] = str(entry["avg_cost"])
            entry["cost_basis"] = str(entry["cost_basis"])
        cash: dict[str, Decimal] = {}
        for state in result.accounts.values():
            cash[state.currency] = cash.get(state.currency, ZERO) + state.cash_balance
        return (
            {
                "positions": [positions[k] for k in sorted(positions)],
                "cash_by_currency": {k: str(v) for k, v in sorted(cash.items())},
                "realized_wac_by_symbol": {
                    k: str(v) for k, v in sorted(realized_by_symbol.items())
                },
            },
            None,
        )
    except Exception as exc:  # simulation is advisory; ledger errors surface as warning
        return None, f"Tahmini pozisyon hesabı yapılamadı: {exc}"


EXCHANGE_GROUPS: tuple[set[str], ...] = (
    {"NASDAQ", "NYSE", "ARCA", "AMEX", "NYSE ARCA", "NGM", "NYQ"},
    {"LSE", "LSEETF", "LONDON"},
    {"XETRA", "XETR"},
    {"SWX", "EBS", "SIX"},
)


def exchange_group(exchange: str | None) -> int | None:
    if not exchange:
        return None
    normalized = exchange.upper().strip()
    for idx, group in enumerate(EXCHANGE_GROUPS):
        if normalized in group:
            return idx
    return None


def pick_instrument(candidates: list, info: dict | None) -> tuple[object | None, bool]:
    """Pick an instrument candidate using FII listing exchange when ambiguous.

    Returns (instrument, uncertain). Uncertain is True when several candidates
    share the symbol and no unique listing-group match exists.
    """
    if not candidates:
        return None, False
    if len(candidates) == 1:
        return candidates[0], False
    listing_group = exchange_group(info.get("listing_exch")) if info else None
    if listing_group is not None:
        group_matches = [
            c for c in candidates if exchange_group(getattr(c, "exchange", None)) == listing_group
        ]
        if len(group_matches) == 1:
            return group_matches[0], False
        if group_matches:
            return group_matches[0], True
    return candidates[0], True


def build_preview(session: Session, parsed: ParsedFile) -> dict:
    instruments = portfolio_service._load_instruments(session)  # noqa: SLF001
    by_symbol: dict[str, list] = {}
    for _inst in instruments.values():
        by_symbol.setdefault(_inst.symbol.upper(), []).append(_inst)
    existing_signatures = {
        _existing_signature(
            tx.transaction_type,
            tx.executed_at,
            tx.quantity,
            tx.unit_price,
            tx.fee,
            tx.currency,
            tx.instrument_id,
        )
        for tx in portfolio_service.list_transactions(session, limit=1000)
    }
    seen_in_file: set = set()
    rows_out: list[dict] = []
    counts = {
        "total": 0,
        "buy": 0,
        "sell": 0,
        "deposit": 0,
        "withdrawal": 0,
        "dividend": 0,
        "fee": 0,
        "error": 0,
        "unsupported": 0,
        "duplicate_possible": 0,
    }
    candidates: list[ParsedRow] = []
    ibkr_realized_by_symbol: dict[str, Decimal] = {}
    fii_by_symbol = {(info.get("symbol") or "").upper(): info for info in parsed.instrument_info}

    for row in parsed.rows:
        counts["total"] += 1
        info_for_row = fii_by_symbol.get((row.symbol or "").upper()) if row.symbol else None
        instrument, match_uncertain = pick_instrument(
            by_symbol.get((row.symbol or "").upper(), []), info_for_row
        )
        row.instrument_id = instrument.id if instrument else None
        warnings = list(row.warnings)
        if match_uncertain and instrument is not None:
            warnings.append(
                "Enstrüman eşleşmesi belirsiz: aynı sembolde birden fazla kayıt var "
                "ve dosya listing bilgisi tekil eşleşme vermedi; satırı incelemeden aktarmayın."
            )
        if row.transaction_type in {"BUY", "SELL"} and instrument is None:
            row.errors.append(
                "Enstrüman eşleşmesi bulunamadı; aktarım öncesi enstrüman "
                "seçin veya satırı atlayın."
            )
            if row.status == "ready":
                row.status = "error"
        if (
            row.transaction_type in {"BUY", "SELL", "DIVIDEND"}
            and instrument is not None
            and row.currency is not None
            and instrument.currency != row.currency
            and row.transaction_type in {"BUY", "SELL"}
        ):
            warnings.append(
                f"Dosya para birimi ({row.currency}) enstrüman para birimiyle "
                f"({instrument.currency}) uyumsuz."
            )
        if instrument is not None and row.symbol:
            info = fii_by_symbol.get(row.symbol.upper())
            if info:
                listing_group = exchange_group(info.get("listing_exch"))
                db_group = exchange_group(instrument.exchange)
                if listing_group is not None and db_group is not None and listing_group != db_group:
                    warnings.append(
                        "Enstrüman eşleşmesi belirsiz: dosya listing "
                        f"({info.get('listing_exch')}, {info.get('security_id')}) ile "
                        f"MarketScope kaydı ({instrument.exchange}) farklı piyasaya ait olabilir; "
                        "satırı incelemeden aktarmayın."
                    )
                if info.get("description") and not row.description:
                    row.description = info["description"]
        duplicate_possible = False
        if row.status == "ready" and row.transaction_type:
            signature = _existing_signature(
                row.transaction_type,
                row.executed_at,
                row.quantity,
                row.unit_price,
                row.fee,
                row.currency,
                row.instrument_id,
            )
            if signature in existing_signatures or signature in seen_in_file:
                duplicate_possible = True
                warnings.append(
                    "Mükerrer olduğu düşünülen kayıt (mevcut defter veya dosya içi tekrar)."
                )
            seen_in_file.add(signature)
            candidates.append(row)
            if row.ibkr_realized_pl is not None and row.symbol:
                ibkr_realized_by_symbol[row.symbol] = (
                    ibkr_realized_by_symbol.get(row.symbol, ZERO) + row.ibkr_realized_pl
                )
        if row.transaction_type:
            counts[row.transaction_type.lower()] = counts.get(row.transaction_type.lower(), 0) + 1
        if row.status == "error":
            counts["error"] += 1
        elif row.status == "unsupported":
            counts["unsupported"] += 1
        if duplicate_possible:
            counts["duplicate_possible"] += 1
        rows_out.append(
            {
                "index": row.index,
                "section": row.section,
                "status": row.status,
                "transaction_type": row.transaction_type,
                "executed_at": row.executed_at.isoformat() if row.executed_at else None,
                "symbol": row.symbol,
                "description": row.description,
                "quantity": float(row.quantity) if row.quantity is not None else None,
                "unit_price": float(row.unit_price) if row.unit_price is not None else None,
                "fee": float(row.fee),
                "currency": row.currency,
                "fx_rate_file": float(row.fx_rate_file) if row.fx_rate_file is not None else None,
                "cash_amount": float(row.cash_amount) if row.cash_amount is not None else None,
                "ibkr_realized_pl": float(row.ibkr_realized_pl)
                if row.ibkr_realized_pl is not None
                else None,
                "instrument_id": row.instrument_id,
                "instrument_symbol": instrument.symbol if instrument else None,
                "transfer_source_currency": row.transfer_source_currency,
                "transfer_dest_currency": row.transfer_dest_currency,
                "fee_currency": row.fee_currency,
                "duplicate_possible": duplicate_possible,
                "warnings": warnings,
                "errors": list(row.errors),
                "raw": row.raw,
            }
        )

    estimate, estimate_warning = _simulate(session, parsed, candidates)
    reconciliation: list[str] = []
    if estimate_warning:
        reconciliation.append(estimate_warning)
    if estimate is not None:
        est_qty = {p["symbol"]: Decimal(p["quantity"]) for p in estimate["positions"]}
        for open_pos in parsed.open_positions:
            symbol = (open_pos.get("symbol") or "").upper()
            try:
                expected = Decimal(open_pos["quantity"]) if open_pos.get("quantity") else None
            except InvalidOperation:
                expected = None
            if symbol and expected is not None and est_qty.get(symbol, ZERO) != expected:
                reconciliation.append(
                    f"Mutabakat farkı {symbol}: dosyadaki açık pozisyon {expected}, "
                    f"tahmini pozisyon {est_qty.get(symbol, ZERO)}."
                )
            if symbol and open_pos.get("cost_basis"):
                try:
                    ibkr_basis = Decimal(open_pos["cost_basis"])
                except InvalidOperation:
                    ibkr_basis = None
                est_basis = Decimal(
                    next(
                        (p["cost_basis"] for p in estimate["positions"] if p["symbol"] == symbol),
                        "0",
                    )
                )
                if ibkr_basis is not None and abs(ibkr_basis - est_basis) > Decimal("0.05"):
                    reconciliation.append(
                        f"Maliyet mutabakat farkı {symbol}: IBKR cost basis {ibkr_basis}, "
                        f"WAC tahmini {est_basis}."
                    )
        for symbol, ibkr_value in sorted(ibkr_realized_by_symbol.items()):
            wac_value = Decimal(estimate["realized_wac_by_symbol"].get(symbol, "0"))
            if abs(ibkr_value - wac_value) > Decimal("0.01"):
                reconciliation.append(
                    f"Gerçekleşmiş K/Z yöntem farkı {symbol}: IBKR {ibkr_value}, "
                    f"beklenen-ortalama-maliyet (WAC) {wac_value}. "
                    "Bu fark maliyet yöntemi farkı olabilir; hata olarak gizlenmedi."
                )
        for currency, ending in sorted(parsed.cash_ending.items()):
            estimated_cash = Decimal(estimate["cash_by_currency"].get(currency, "0"))
            if abs(ending - estimated_cash) > Decimal("0.05"):
                reconciliation.append(
                    f"Nakit mutabakat farkı ({currency}): Cash Report ending cash {ending}, "
                    f"defter tahmini {estimated_cash}. "
                    "Fark; Marketscope'ta kayıtlı önceki bakiyeden veya aktarılamayan "
                    "satırlardan kaynaklanıyor olabilir."
                )
    currencies = sorted(
        {r.currency for r in parsed.rows if r.currency}
        | {r.transfer_dest_currency for r in parsed.rows if r.transfer_dest_currency}
        | {c for c in parsed.cash_ending}
    )
    return {
        "broker": parsed.broker,
        "format_type": parsed.format_type,
        "base_currency": parsed.base_currency,
        "summary": counts,
        "currencies": currencies,
        "rows": rows_out,
        "estimated_positions": estimate["positions"] if estimate else [],
        "estimated_cash_by_currency": estimate["cash_by_currency"] if estimate else {},
        "open_positions": parsed.open_positions,
        "cash_ending_by_currency": {k: float(v) for k, v in parsed.cash_ending.items()},
        "instrument_info": [
            {
                k: info.get(k)
                for k in ("symbol", "description", "security_id", "listing_exch", "type")
            }
            for info in parsed.instrument_info
        ],
        "reconciliation_warnings": reconciliation,
        "file_warnings": parsed.file_warnings,
    }


# ---------------------------------------------------------------------------
# Commit
# ---------------------------------------------------------------------------


@dataclass
class ImportDecision:
    index: int
    include: bool = True
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    fee: Decimal | None = None
    fx_rate: Decimal | None = None
    instrument_id: int | None = None
    transaction_type: str | None = None


def commit_import(
    session: Session,
    parsed: ParsedFile,
    *,
    file_hash: str,
    account_by_currency: dict[str, int],
    decisions: dict[int, ImportDecision],
    allow_duplicate_indexes: set[int],
    file_name: str | None = None,
    file_size: int = 0,
) -> dict:
    """Create selected rows atomically; caller owns commit/rollback."""
    instruments = portfolio_service._load_instruments(session)  # noqa: SLF001
    by_symbol: dict[str, list] = {}
    for _inst in instruments.values():
        by_symbol.setdefault(_inst.symbol.upper(), []).append(_inst)
    accounts = {a.id: a for a in portfolio_service.list_accounts(session)}
    by_index = {row.index: row for row in parsed.rows}

    problems: list[str] = []
    inputs: list[tuple[int, TransactionInput]] = []
    for index, decision in sorted(decisions.items()):
        row = by_index.get(index)
        if row is None:
            problems.append(f"Satır {index}: önizlemede bulunamadı.")
            continue
        if not decision.include:
            continue
        if row.status == "unsupported":
            problems.append(f"Satır {index}: desteklenmeyen satır aktarılamaz.")
            continue
        currency = row.currency
        if currency is None:
            problems.append(f"Satır {index}: para birimi eksik.")
            continue
        account_id = account_by_currency.get(currency)
        account = accounts.get(account_id) if account_id else None
        if account is None:
            problems.append(f"Satır {index}: {currency} için hedef hesap seçilmedi.")
            continue
        tx_type = decision.transaction_type or row.transaction_type
        if tx_type is None:
            problems.append(f"Satır {index}: işlem türü belirlenemedi.")
            continue
        instrument_id = decision.instrument_id
        if instrument_id is None and row.symbol:
            info = next(
                (
                    item
                    for item in parsed.instrument_info
                    if (item.get("symbol") or "").upper() == row.symbol.upper()
                ),
                None,
            )
            picked, _uncertain = pick_instrument(by_symbol.get(row.symbol.upper(), []), info)
            instrument_id = picked.id if picked else row.instrument_id
        qty = decision.quantity if decision.quantity is not None else row.quantity
        price = decision.unit_price if decision.unit_price is not None else row.unit_price
        fee = decision.fee if decision.fee is not None else row.fee
        if qty is None or qty <= ZERO or price is None or price <= ZERO:
            problems.append(f"Satır {index}: miktar/fiyat eksik veya geçersiz.")
            continue
        if tx_type in {"BUY", "SELL"} and instrument_id is None:
            problems.append(f"Satır {index}: enstrüman eşleşmesi yok.")
            continue
        if tx_type in {"DEPOSIT", "WITHDRAWAL", "FEE"} and account.currency != currency:
            problems.append(
                f"Satır {index}: nakit işlemi için seçili hesap para birimi {currency} olmalıdır."
            )
            continue
        if tx_type == "TRANSFER" and row.transfer_dest_currency:
            dest_id = account_by_currency.get(row.transfer_dest_currency)
            dest = accounts.get(dest_id) if dest_id else None
            fx_transfer = decision.fx_rate
            if fx_transfer is None:
                fx_transfer = row.fx_rate_file
            if dest is None:
                problems.append(
                    f"Satır {index}: {row.transfer_dest_currency} hedef hesabı seçilmedi."
                )
                continue
            if dest.id == account.id:
                problems.append(f"Satır {index}: kaynak ve hedef hesap aynı olamaz.")
                continue
            if account.currency != (row.transfer_source_currency or currency):
                problems.append(
                    f"Satır {index}: kaynak hesap para birimi "
                    f"{row.transfer_source_currency or currency} olmalıdır."
                )
                continue
            if fx_transfer is None or fx_transfer <= ZERO:
                problems.append(f"Satır {index}: transfer kuru eksik (tahmin edilmez).")
                continue
            note_transfer = f"IBKR import {file_hash[:8]} | Forex {row.symbol or ''}".strip()
            inputs.append(
                (
                    index,
                    TransactionInput(
                        account_id=account.id,
                        transaction_type="TRANSFER",
                        executed_at=row.executed_at or datetime.min,
                        quantity=qty,
                        unit_price=ONE,
                        fee=ZERO,
                        currency=row.transfer_source_currency or currency,
                        fx_rate=fx_transfer,
                        transfer_account_id=dest.id,
                        note=note_transfer[:500],
                    ),
                )
            )
            if fee > ZERO and row.fee_currency:
                fee_account_id = account_by_currency.get(row.fee_currency)
                fee_account = accounts.get(fee_account_id) if fee_account_id else None
                if fee_account is None or fee_account.currency != row.fee_currency:
                    problems.append(
                        f"Satır {index}: komisyon için {row.fee_currency} hesabı bulunamadı."
                    )
                else:
                    inputs.append(
                        (
                            index,
                            TransactionInput(
                                account_id=fee_account.id,
                                transaction_type="FEE",
                                executed_at=row.executed_at or datetime.min,
                                quantity=fee,
                                unit_price=ONE,
                                fee=ZERO,
                                currency=row.fee_currency,
                                fx_rate=ONE,
                                note=f"{note_transfer} | Forex komisyonu"[:500],
                            ),
                        )
                    )
            continue
        fx_rate: Decimal | None
        if account.currency == currency:
            fx_rate = ONE
        elif decision.fx_rate is not None:
            fx_rate = decision.fx_rate
        elif row.fx_rate_file is not None:
            fx_rate = row.fx_rate_file
        else:
            problems.append(
                f"Satır {index}: farklı para birimli işlem için işlem anı "
                "kuru eksik (tahmin edilmez)."
            )
            continue
        note_core = f"IBKR import {file_hash[:8]}"
        if row.description:
            note_core = f"{note_core} | {row.description[:160]}"
        inputs.append(
            (
                index,
                TransactionInput(
                    account_id=account.id,
                    transaction_type=tx_type,
                    executed_at=row.executed_at or datetime.min,
                    quantity=qty,
                    unit_price=price,
                    fee=fee,
                    currency=currency,
                    fx_rate=fx_rate,
                    instrument_id=instrument_id if tx_type in {"BUY", "SELL", "DIVIDEND"} else None,
                    note=note_core[:500],
                ),
            )
        )
    if problems:
        raise PortfolioValidationError("Aktarım doğrulanamadı: " + " ".join(problems))

    inputs.sort(key=lambda item: (item[1].executed_at, item[0]))
    created_ids: list[int] = []
    created_by_index: dict[int, int] = {}
    conflicts: list[str] = []
    for index, payload in inputs:
        try:
            created = portfolio_service.create_transaction(
                session, payload, allow_duplicate=index in allow_duplicate_indexes
            )
            created_ids.append(created.id)
            created_by_index.setdefault(index, created.id)
        except PortfolioConflictError as exc:
            conflicts.append(f"Satır {index}: {exc}")
            session.rollback()
            inputs = []
            break
    if conflicts:
        raise PortfolioConflictError(
            "Mükerrer kayıt nedeniyle aktarım iptal edildi (hiçbir işlem yazılmadı): "
            + " ".join(conflicts)
        )

    by_type: dict[str, int] = {}
    for _index, payload in inputs:
        by_type[payload.transaction_type] = by_type.get(payload.transaction_type, 0) + 1

    # Privacy-safe audit trail: masked/structured fields only, never raw CSV.
    skipped_count = sum(
        1
        for row in parsed.rows
        if row.index not in created_by_index
        and not (decisions.get(row.index) and decisions[row.index].include)
    )
    batch = import_audit.create_import_batch(
        session,
        broker="IBKR",
        format_type=parsed.format_type or "unknown",
        file_hash=file_hash,
        file_name=file_name,
        file_size=file_size,
        status="committed",
        total_rows=len(parsed.rows),
        created_count=len(created_ids),
        skipped_count=skipped_count,
        error_count=0,
        summary={"by_type": dict(sorted(by_type.items())), "format_type": parsed.format_type},
    )
    for row in parsed.rows:
        tx_id = created_by_index.get(row.index)
        if tx_id is not None:
            row_status = "imported"
            action = "imported"
            ledger_effect = "transaction"
        elif row.status == "unsupported":
            row_status = "unsupported"
            action = "unsupported"
            ledger_effect = "none"
        elif row.status == "error":
            row_status = "error"
            action = "error"
            ledger_effect = "none"
        else:
            row_status = "skipped"
            action = "skipped"
            ledger_effect = "none"
        import_audit.add_import_source_row(
            session,
            batch,
            source_index=row.index,
            status=row_status,
            action=action,
            operation=row.transaction_type or row.section,
            coin=row.symbol,
            classification=row.transaction_type or row.section,
            ledger_effect=ledger_effect,
            warnings=row.warnings,
            errors=row.errors,
            transaction_id=tx_id,
        )

    overview = portfolio_service.build_portfolio_overview(session, parsed.base_currency or "TRY")
    return {
        "file_hash": file_hash,
        "created_count": len(created_ids),
        "created_ids": created_ids,
        "by_type": by_type,
        "overview": overview,
    }
