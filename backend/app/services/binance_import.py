"""Binance Transaction History CSV parser, classifier and preview builders.

Parsing/classification is pure and never writes to the database, never calls a
market-data provider, never logs raw rows and never retains User ID or raw
wallet references in its data model or preview response.  Stage 3 plan/commit
orchestration lives in ``binance_commit.py`` and reuses the deterministic event
builders in this module.
"""

from __future__ import annotations

import csv
import hashlib
import io
import itertools
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from app.services.broker_import import MAX_IMPORT_BYTES, MAX_IMPORT_ROWS
from app.services.portfolio import PortfolioValidationError

BINANCE_HEADER = ("User ID", "Time", "Account", "Operation", "Coin", "Change", "Remark")
BINANCE_FORMAT_TYPE = "transaction_history"
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
_FORMULA_PREFIXES = ("=", "+", "@")
_COIN_RE = re.compile(r"^[A-Z0-9]{1,32}$")
_REF_RE = re.compile(r"^Ref\s*-\s*(\S+)$")
_CAMPAIGN_REF_RE = re.compile(r"^P_[A-Z0-9]+$")
_TIMEZONE_RE = re.compile(r"\((UTC[+-]\d{1,2})(?::?(\d{2}))?\)", re.IGNORECASE)

PENDING_CANDIDATE_STATUS = "CANDIDATE_PENDING_MODEL_AND_MAPPING_DECISION"
PENDING_UNRESOLVED_STATUS = "UNRESOLVED_DECISION"
PENDING_REVIEW_LEDGER_EFFECT = "PENDING_REVIEW"
_PENDING_STATUSES = frozenset({PENDING_CANDIDATE_STATUS, PENDING_UNRESOLVED_STATUS})

# Auto-policy pending statuses and opening-balance policy (D-035).
PENDING_REWARD_VALUATION = "PENDING_REWARD_VALUATION"
PENDING_CONVERT_VALUATION = "PENDING_CONVERT_VALUATION"
PENDING_CONVERT_PAIRING = "PENDING_CONVERT_PAIRING"
PENDING_CONVERT_INCOMPLETE = "PENDING_CONVERT_INCOMPLETE"
PENDING_TOKEN_MIGRATION = "PENDING_TOKEN_MIGRATION_VERIFICATION"
PENDING_THIRDPARTY_TRANSFER = "PENDING_THIRDPARTY_TRANSFER_VERIFICATION"
PENDING_SMALL_ASSET_PAIRING = "PENDING_SMALL_ASSET_PAIRING"
PENDING_SMALL_ASSET_INVENTORY = "PENDING_SOURCE_INVENTORY"
PENDING_TRADE_INVENTORY = "PENDING_TRADE_INVENTORY"
PENDING_FEE_COST_BASIS = "PENDING_FEE_COST_BASIS"
PENDING_INTERNAL_TRANSFER = "PENDING_INTERNAL_TRANSFER_PAIRING"
PENDING_EVENT_OVERLAP = "PENDING_EVENT_OVERLAP"
PENDING_OPENING_BALANCE = "PENDING_OPENING_BALANCE"
PENDING_REVIEW_STATUS = "pending_review"
_AUTO_IMPORT_KINDS = frozenset({"BUY", "SELL", "SWAP", "SMALL_ASSET_EXCHANGE", "REWARD"})
OPENING_BALANCE_POLICY_COINS = frozenset({"ALGO", "BTC", "BUSD", "USDT"})
# Explicitly user-verified external transfers (Binance TR -> Binance Global).
# Key: (executed_at ISO seconds, coin, signed change). Source account is stored
# only as explanatory transaction metadata; Binance TR is not modelled as an
# account. All other thirdparty transfers remain pending.
VERIFIED_EXTERNAL_TRANSFERS: dict[tuple[str, str, Decimal], str] = {
    ("2022-04-12T14:45:49", "AVAX", Decimal("0.34946")): "Binance TR",
    ("2022-04-14T15:32:31", "USDT", Decimal("142.1668585")): "Binance TR",
}
_DUAL_INVESTMENT_OPS = frozenset(
    {"Dual Investment - Subscription", "Dual Investment - Settlement"}
)
_DUAL_SAVINGS_OP = "Dual Savings Settlement"

# Operation classification is an explicit allowlist.  Unknown operations must
# stay unsupported; ambiguous known operations are marked as needing a user
# decision rather than being forced into another transaction type.
_OPERATION_SPECS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "Transaction Buy": ("BUY", "BUY", ()),
    "Transaction Sold": ("SELL", "SELL", ()),
    "Transaction Spend": ("TRADE_SPEND", "TRADE_LEG", ()),
    "Transaction Revenue": ("TRADE_REVENUE", "TRADE_LEG", ()),
    "Transaction Fee": ("TRADE_FEE", "TRADE_LEG", ()),
    "Binance Convert": ("SWAP", "SWAP", ()),
    "Small Assets Exchange BNB": (
        "SMALL_ASSET_EXCHANGE",
        "SMALL_ASSET_EXCHANGE",
        (),
    ),
    "Asset Recovery": (
        "TOKEN_MIGRATION_OUT",
        "TOKEN_MIGRATION",
        ("token_migration_confirmation_required",),
    ),
    "Token Swap - Distribution": (
        "TOKEN_MIGRATION_IN",
        "TOKEN_MIGRATION",
        ("token_migration_confirmation_required",),
    ),
    "Simple Earn Locked Rewards": ("REWARD", "REWARD", ()),
    "Simple Earn Flexible Interest": ("REWARD", "REWARD", ()),
    "Staking Rewards": ("REWARD", "REWARD", ()),
    "BNB Vault Rewards": ("REWARD", "REWARD", ()),
    "HODLer Airdrops Distribution": ("REWARD", "REWARD", ()),
    "Launchpool Airdrop - System Distribution": ("REWARD", "REWARD", ()),
    "Launchpool Airdrop - User Claim Distribution": ("REWARD", "REWARD", ()),
    "Airdrop Assets": ("REWARD", "REWARD", ()),
    "Campaign Related Reward": ("REWARD", "REWARD", ()),
    "Cash Voucher": ("REWARD", "REWARD", ()),
    "Referral Commission": ("REWARD", "REWARD", ()),
    "Dual Investment - Subscription": (
        "DUAL_INVESTMENT_PENDING",
        PENDING_REVIEW_LEDGER_EFFECT,
        (),
    ),
    "Dual Investment - Settlement": (
        "DUAL_INVESTMENT_PENDING",
        PENDING_REVIEW_LEDGER_EFFECT,
        (),
    ),
    "Dual Savings Settlement": (
        "DUAL_SAVINGS_PENDING",
        PENDING_REVIEW_LEDGER_EFFECT,
        (),
    ),
    "Simple Earn Flexible Subscription": ("INTERNAL_TRANSFER", "INTERNAL_NO_LEDGER", ()),
    "Simple Earn Flexible Redemption": ("INTERNAL_TRANSFER", "INTERNAL_NO_LEDGER", ()),
    "Simple Earn Locked Subscription": ("INTERNAL_TRANSFER", "INTERNAL_NO_LEDGER", ()),
    "Simple Earn Locked Redemption": ("INTERNAL_TRANSFER", "INTERNAL_NO_LEDGER", ()),
    "Staking Purchase": ("INTERNAL_TRANSFER", "INTERNAL_NO_LEDGER", ()),
    "Staking Redemption": ("INTERNAL_TRANSFER", "INTERNAL_NO_LEDGER", ()),
    "Transfer Between Spot and Funding": ("INTERNAL_TRANSFER", "INTERNAL_NO_LEDGER", ()),
    "Thirdparty Wallet Transfer": (
        "ASSET_TRANSFER",
        "ASSET_TRANSFER",
        ("transfer_counterparty_decision_required",),
    ),
}

_REWARD_CATEGORIES: dict[str, str] = {
    "Simple Earn Flexible Interest": "flexible_earn",
    "Simple Earn Locked Rewards": "locked_earn",
    "Staking Rewards": "staking",
    "BNB Vault Rewards": "bnb_vault",
    "HODLer Airdrops Distribution": "hodler_airdrop",
    "Launchpool Airdrop - System Distribution": "launchpool_airdrop",
    "Launchpool Airdrop - User Claim Distribution": "launchpool_airdrop",
    "Airdrop Assets": "airdrop",
    "Campaign Related Reward": "campaign_reward",
    "Cash Voucher": "cash_voucher",
    "Referral Commission": "referral_commission",
}

_SMALL_ASSET_REMARK_RE = re.compile(r"^([A-Z0-9]{1,32}) to BNB$")
_SAFE_REMARK_LABELS = frozenset({"Binance Earn", "Binance Launchpool", "Ref"})
_MASKED_REMARK_LABEL = "Açıklama (maskeli)"

_DECISION_MESSAGES = {
    "dual_savings_confirmation_required": (
        "Dual Savings Settlement gelir/settlement niteliği kullanıcı tarafından doğrulanmalı."
    ),
    "reward_valuation_required": (
        "Ödül için doğrulanmış USD fiyatı veya açık kullanıcı değerlemesi gereklidir; "
        "otomatik sıfır maliyet kullanılamaz."
    ),
    "small_asset_pairing_ambiguous": (
        "Small Assets Exchange BNB çifti Remark/hesap/zaman/BNB karşılığı ile tek anlamlı "
        "doğrulanamadı; kullanıcı kararı gerekir."
    ),
    "event_overlap_decision_required": (
        "Kısmi/çelişkili çakışan olay kullanıcı kararı gerektirir; olay atlanabilir."
    ),
    "file_already_imported": (
        "Aynı Binance dosyası daha önce içe aktarıldı; tekrar içe aktarma engellendi."
    ),
    "token_migration_confirmation_required": (
        "Asset Recovery + Token Swap token migration olarak kullanıcı onayıyla işlenmeli."
    ),
    "transfer_counterparty_decision_required": (
        "Thirdparty Wallet Transfer karşı tarafı, IBKR eşleşmesi ve maliyet tabanı "
        "kullanıcı kararı gerektirir."
    ),
    "convert_pairing_ambiguous": (
        "Binance Convert bacakları tek anlamlı eşleşmiyor; eşleştirme kullanıcı kararı gerektirir."
    ),
    "convert_valuation_not_1to1": (
        "Binance Convert değerlemesi 1:1 varsayılmaz; kullanıcı/doğrulanmış fiyat kararı gerekir."
    ),
    "convert_incomplete_group": (
        "Binance Convert grubu eksik/tek taraflı; kullanıcı kararı gerekir."
    ),
    "trade_pairing_ambiguous": (
        "Aynı zaman grubundaki trade bacakları belirsiz; kullanıcı kararı gerekir."
    ),
    "sell_pairing_ambiguous": (
        "Aynı saniyedeki satış/gelir eşleşmesi belirsiz; kullanıcı kararı gerekir."
    ),
    "spot_funding_pairing_ambiguous": (
        "Spot/Funding iç transfer çifti belirsiz; pending audit'e alındı."
    ),
    "source_inventory_due_pending_events": (
        "Kaynak varlık bakiyesi pending ödüller/eksik geçmiş nedeniyle doğrulanamadı; "
        "işlem pending audit'e alındı, tahmini bakiye üretilmedi."
    ),
    "inventory_due_pending_events": (
        "İşlem için gerekli varlık bakiyesi pending kayıtlar nedeniyle doğrulanamadı; "
        "işlem pending audit'e alındı, yapay dengeleme üretilmedi."
    ),
    "fee_asset_cost_basis_unknown": (
        "Ücret varlığının maliyet tabanı bilinmiyor; ücret değeri hesaplanamadığı için "
        "işlem pending audit'e alındı."
    ),
    "opening_quantity_uncertain_due_pending_events": (
        "Açılış miktarı pending olaylar nedeniyle güvenilir biçimde belirlenemedi; "
        "açılış durumu pending audit'te tutuldu."
    ),
}


class BinanceImportError(PortfolioValidationError):
    """File-level error for Binance CSV preview (invalid format, limits, headers)."""


@dataclass
class ParsedBinanceRow:
    index: int
    file_line: int
    executed_at: datetime | None
    account: str | None
    operation: str | None
    coin: str | None
    change: Decimal | None
    remark_safe: str | None = None
    source_ref_hash: str | None = None
    remark_fingerprint: str | None = None
    identity_strength: str = "content_candidate"
    classification: str = "UNKNOWN"
    ledger_effect: str = "NONE"
    status: str = "classified"
    decision_codes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    operation_known: bool = False
    reward_category: str | None = None
    source_event_candidate_key: str | None = None
    event_group_id: str | None = None
    duplicate_kind: str | None = None
    overlap_status: str | None = None
    previous_overlap_kind: str | None = None

    @property
    def requires_user_decision(self) -> bool:
        return self.status == "needs_user_decision" or bool(self.decision_codes)


@dataclass
class ParsedBinanceFile:
    encoding: str
    delimiter: str
    header: list[str]
    rows: list[ParsedBinanceRow]
    total_data_rows: int
    blank_rows: int = 0
    file_warnings: list[str] = field(default_factory=list)
    file_hash: str = ""


def _decode(data: bytes) -> tuple[str, str]:
    try:
        return data.decode("utf-8-sig"), "utf-8-sig"
    except UnicodeDecodeError:
        return data.decode("cp1252"), "cp1252"


def _clean(value: str | None) -> str:
    return (value or "").strip().strip('"')


def _sniff_delimiter(text: str) -> str:
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        return dialect.delimiter
    except csv.Error:
        return ","


def is_binance_csv(data: bytes) -> bool:
    """Return True when the first non-empty CSV row is the Binance header."""
    if not data:
        return False
    try:
        text, _ = _decode(data)
    except UnicodeDecodeError:
        return False
    first_line = next((line for line in text.splitlines() if line.strip()), "")
    if not first_line:
        return False
    try:
        header = next(csv.reader([first_line], delimiter=_sniff_delimiter(first_line)))
    except csv.Error:
        return False
    normalized = tuple(_clean(col) for col in header)
    return normalized == BINANCE_HEADER


def parse_binance_csv(data: bytes) -> tuple[ParsedBinanceFile, str]:
    """Parse Binance transaction history bytes in memory; returns (parsed, sha256)."""
    if len(data) > MAX_IMPORT_BYTES:
        raise BinanceImportError(
            f"Dosya boyutu en fazla {MAX_IMPORT_BYTES // 1_000_000} MB olabilir."
        )
    file_hash = hashlib.sha256(data).hexdigest()
    if not data.strip():
        raise BinanceImportError("Dosya boş görünüyor.")
    text, encoding = _decode(data)
    if not text.strip():
        raise BinanceImportError("Dosya boş görünüyor.")
    delimiter = _sniff_delimiter(text)
    try:
        records = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    except csv.Error as exc:
        raise BinanceImportError("CSV okunamadı.") from exc
    records = [record for record in records if record is not None]
    if not records:
        raise BinanceImportError("CSV içinde okunabilir satır bulunamadı.")
    header = [_clean(col) for col in records[0]]
    if tuple(header) != BINANCE_HEADER:
        raise BinanceImportError(
            "Dosya formatı tanınmadı. Binance Transaction History başlıkları bekleniyor."
        )
    data_records = records[1:]
    if len(data_records) > MAX_IMPORT_ROWS:
        raise BinanceImportError(f"Satır sayısı en fazla {MAX_IMPORT_ROWS} olabilir.")
    header_index = {name: idx for idx, name in enumerate(header)}
    parsed_rows: list[ParsedBinanceRow] = []
    blank_rows = 0
    for record_index, record in enumerate(data_records, start=1):
        file_line = record_index + 1
        row = _parse_row(record, header_index, record_index, file_line)
        if row.classification == "BLANK":
            blank_rows += 1
        parsed_rows.append(row)
    if not parsed_rows:
        raise BinanceImportError("Dosyada veri satırı bulunamadı.")
    _assign_candidate_keys(parsed_rows)
    parsed = ParsedBinanceFile(
        encoding=encoding,
        delimiter=delimiter,
        header=header,
        rows=parsed_rows,
        total_data_rows=len(parsed_rows),
        blank_rows=blank_rows,
        file_hash=file_hash,
    )
    if parsed.blank_rows:
        parsed.file_warnings.append(f"{parsed.blank_rows} boş satır hata olarak işaretlendi.")
    return parsed, file_hash


def _parse_row(
    record: list[str],
    header_index: dict[str, int],
    index: int,
    file_line: int,
) -> ParsedBinanceRow:
    row = ParsedBinanceRow(
        index=index,
        file_line=file_line,
        executed_at=None,
        account=None,
        operation=None,
        coin=None,
        change=None,
    )
    if not record or not any(_clean(cell) for cell in record):
        row.classification = "BLANK"
        row.ledger_effect = "NONE"
        row.status = "error"
        row.errors.append("Boş satır.")
        return row

    values = {
        name: _clean(record[pos]) if pos < len(record) else ""
        for name, pos in header_index.items()
        if name != "User ID"
    }
    if len(record) != len(BINANCE_HEADER):
        row.errors.append(
            f"Sütun sayısı uyuşmuyor (beklenen {len(BINANCE_HEADER)}, gelen {len(record)})."
        )

    time_text = values.get("Time", "")
    account = values.get("Account", "") or None
    operation = values.get("Operation", "") or None
    coin = (values.get("Coin", "") or "").upper() or None
    change_text = values.get("Change", "")
    remark_raw = values.get("Remark", "")

    row.account = account[:32] if account else None
    row.operation = operation[:120] if operation else None
    row.coin = coin
    if account and account not in {"Spot", "Funding"}:
        row.warnings.append(f"Bilinmeyen hesap etiketi: {row.account}")

    # Remark is sanitized immediately; raw wallet/campaign references and
    # arbitrary personal notes never enter the parsed model or preview.
    # Only explicitly recognized safe patterns keep a human-readable label;
    # unknown remarks are replaced with a constant masked label and only a
    # non-reversible fingerprint is kept for duplicate-candidate identity.
    if remark_raw:
        ref_match = _REF_RE.match(remark_raw)
        small_asset_match = _SMALL_ASSET_REMARK_RE.fullmatch(remark_raw)
        if ref_match:
            row.remark_safe = "Güvenilir referans (maskeli)"
            row.source_ref_hash = hashlib.sha256(ref_match.group(1).encode("utf-8")).hexdigest()
            row.remark_fingerprint = row.source_ref_hash
            row.identity_strength = "strong_ref_hash"
        elif _CAMPAIGN_REF_RE.match(remark_raw):
            row.remark_safe = "Kampanya referansı (maskeli)"
            row.source_ref_hash = hashlib.sha256(remark_raw.encode("utf-8")).hexdigest()
            row.remark_fingerprint = row.source_ref_hash
        elif small_asset_match is not None:
            row.remark_safe = f"{small_asset_match.group(1)} to BNB"
        elif remark_raw in _SAFE_REMARK_LABELS:
            row.remark_safe = remark_raw
        else:
            row.remark_safe = _MASKED_REMARK_LABEL
            row.remark_fingerprint = hashlib.sha256(remark_raw.encode("utf-8")).hexdigest()

    if not time_text:
        row.errors.append("Time alanı eksik.")
    else:
        try:
            row.executed_at = datetime.strptime(time_text, TIME_FORMAT)
        except ValueError:
            row.errors.append("Time alanı geçerli bir tarih/saat değil.")
    if not account:
        row.errors.append("Account alanı eksik.")
    if not operation:
        row.errors.append("Operation alanı eksik.")
    if not coin:
        row.errors.append("Coin alanı eksik.")
    elif not _COIN_RE.fullmatch(coin):
        row.errors.append("Coin sembolü geçersiz biçimde.")

    if not change_text:
        row.errors.append("Change alanı eksik.")
    elif change_text.startswith(_FORMULA_PREFIXES):
        row.errors.append("Change alanında formül benzeri hücre reddedildi.")
    else:
        try:
            change = Decimal(change_text)
        except InvalidOperation:
            row.errors.append("Change alanı sayı olarak okunamadı.")
        else:
            if not change.is_finite():
                row.errors.append("Change alanı sonlu bir sayı değil.")
            elif change == 0:
                row.errors.append("Change alanı sıfır olamaz.")
            else:
                exponent = change.as_tuple().exponent
                if isinstance(exponent, int) and -exponent > 8:
                    row.errors.append("Change alanı 8 ondalık sınırını aşıyor.")
                else:
                    row.change = change

    parse_errors_present = bool(row.errors)
    spec = _OPERATION_SPECS.get(operation or "")
    if spec is None:
        row.errors.append("Tanınmayan Operation türü.")
        if parse_errors_present:
            row.classification = "ERROR"
            row.ledger_effect = "NONE"
            row.status = "error"
        else:
            row.classification = "UNKNOWN"
            row.ledger_effect = "UNKNOWN"
            row.status = "unsupported"
        return row
    else:
        row.operation_known = True
        row.reward_category = _REWARD_CATEGORIES.get(operation or "")
        classification, ledger_effect, decision_codes = spec
        if operation == "Thirdparty Wallet Transfer":
            if row.change is not None and row.change > 0:
                row.classification = "ASSET_TRANSFER_IN"
                row.ledger_effect = "ASSET_TRANSFER_IN"
            elif row.change is not None and row.change < 0:
                row.classification = "ASSET_TRANSFER_OUT"
                row.ledger_effect = "ASSET_TRANSFER_OUT"
            else:
                row.classification = classification
                row.ledger_effect = ledger_effect
        else:
            row.classification = classification
            row.ledger_effect = ledger_effect
        if decision_codes:
            row.decision_codes.extend(decision_codes)
            row.status = "needs_user_decision"
        elif ledger_effect == "INTERNAL_NO_LEDGER":
            row.status = "internal_no_ledger"

    if parse_errors_present:
        row.status = "error"
        row.classification = "ERROR"
        row.ledger_effect = "NONE"
        row.decision_codes = []
    return row


def _assign_candidate_keys(rows: list[ParsedBinanceRow]) -> None:
    """Assign deterministic candidate keys; never claim a universal transaction ID.

    Identical legitimate source rows receive distinct occurrence suffixes so
    they are not collapsed.  File-hash/Ref-hash matches will be evaluated in
    later stages as exact/strong signals; this key is only a content candidate.
    """
    occurrences: Counter[tuple[str, ...]] = Counter()
    for row in rows:
        parts = [
            "binance",
            row.executed_at.isoformat(timespec="seconds") if row.executed_at else "",
            row.account or "",
            row.operation or "",
            row.coin or "",
            format(row.change, "f") if row.change is not None else "",
            row.source_ref_hash or row.remark_fingerprint or row.remark_safe or "",
        ]
        base = tuple(parts)
        occurrences[base] += 1
        occurrence = occurrences[base]
        materials = [*parts, str(occurrence)]
        row.source_event_candidate_key = hashlib.sha256(
            "|".join(materials).encode("utf-8")
        ).hexdigest()


def _timezone_hint_from_file_name(file_name: str | None) -> str:
    if not file_name:
        return "Belirtilmemiş (dosya adı)"
    match = _TIMEZONE_RE.search(file_name)
    if not match:
        return "Belirtilmemiş (dosya adı)"
    label = match.group(1).upper()
    if match.group(2):
        label = f"{label}:{match.group(2)}"
    return f"{label} (dosya adı)"


def _decimal_text(value: Decimal | None) -> str | None:
    if value is None:
        return None
    normalized = value.normalize()
    if normalized == 0:
        return "0"
    return format(normalized, "f")


def _event_group_id(kind: str, source_rows: list[int]) -> str:
    digest = hashlib.sha256(f"{kind}|{','.join(map(str, source_rows))}".encode()).hexdigest()
    return f"evt-{kind.lower()}-{digest[:12]}"


def _leg(direction: str, role: str, coin: str, quantity: Decimal) -> dict:
    return {
        "direction": direction,
        "role": role,
        "coin": coin,
        "quantity": _decimal_text(abs(quantity)) or "0",
    }


def _add_decision(row: ParsedBinanceRow, code: str) -> None:
    if row.status in {"error", "unsupported"}:
        return
    if code not in row.decision_codes:
        row.decision_codes.append(code)
    row.status = "needs_user_decision"


def _row_decision_message(code: str) -> str:
    return _DECISION_MESSAGES.get(code, code)


def _pair_sells(
    solds: list[ParsedBinanceRow],
    revenues: list[ParsedBinanceRow],
) -> tuple[list[tuple[ParsedBinanceRow, ParsedBinanceRow]] | None, str]:
    """Pair same-timestamp sells and revenues using price consistency."""
    if len(solds) != len(revenues) or not solds:
        return None, "missing_leg"
    if len(solds) == 1:
        return [(solds[0], revenues[0])], "single_pair"
    if len(solds) > 6:
        return None, "too_many_legs"
    valid_solds = [row for row in solds if row.change is not None and row.coin]
    valid_revenues = [row for row in revenues if row.change is not None and row.coin]
    if len(valid_solds) != len(solds) or len(valid_revenues) != len(revenues):
        return None, "invalid_leg"
    best: list[tuple[ParsedBinanceRow, ParsedBinanceRow]] | None = None
    best_spread: Decimal | None = None
    for permutation in itertools.permutations(valid_revenues):
        prices: list[Decimal] = []
        for sold, revenue in zip(valid_solds, permutation, strict=True):
            assert sold.change is not None and revenue.change is not None
            prices.append(abs(revenue.change) / abs(sold.change))
        if not prices or min(prices) <= 0:
            continue
        spread = (max(prices) - min(prices)) / min(prices)
        if best_spread is None or spread < best_spread:
            best_spread = spread
            best = list(zip(valid_solds, list(permutation), strict=True))
    if best is None or best_spread is None:
        return None, "invalid_price"
    if best_spread > Decimal("0.01"):
        return None, "price_spread_too_wide"
    return best, "matched_by_price_invariant"


def _pair_fees(
    paired_sells: list[tuple[ParsedBinanceRow, ParsedBinanceRow]],
    fees: list[ParsedBinanceRow],
) -> tuple[list[ParsedBinanceRow | None] | None, str]:
    if not fees:
        return [None for _ in paired_sells], "no_fee"
    if len(fees) != len(paired_sells):
        return None, "fee_count_mismatch"
    if len(fees) == 1:
        return [fees[0]], "single_fee"
    if len(fees) > 6:
        return None, "too_many_fees"
    valid_fees = [fee for fee in fees if fee.change is not None and fee.coin]
    if len(valid_fees) != len(fees):
        return None, "invalid_fee"
    all_revenue_same_coin = len({revenue.coin for _, revenue in paired_sells}) == 1
    all_fee_same_coin = len({fee.coin for fee in valid_fees}) == 1
    if all_revenue_same_coin and all_fee_same_coin:
        best_order: list[ParsedBinanceRow] | None = None
        best_spread: Decimal | None = None
        for permutation in itertools.permutations(valid_fees):
            ratios: list[Decimal] = []
            for (_, revenue), fee in zip(paired_sells, permutation, strict=True):
                if revenue.change is None or fee.change is None or revenue.change == 0:
                    continue
                ratios.append(abs(fee.change) / abs(revenue.change))
            if not ratios or min(ratios) <= 0:
                continue
            spread = (max(ratios) - min(ratios)) / min(ratios)
            if best_spread is None or spread < best_spread:
                best_spread = spread
                best_order = list(permutation)
        if best_order is not None and best_spread is not None and best_spread <= Decimal("0.01"):
            return best_order, "matched_by_fee_ratio"
        return None, "fee_ratio_ambiguous"
    return None, "fee_coin_mismatch"


def _build_trade_events(
    rows: list[ParsedBinanceRow],
) -> list[dict]:
    events: list[dict] = []
    groups: dict[tuple[str, datetime | None], list[ParsedBinanceRow]] = defaultdict(list)
    trade_ops = {
        "Transaction Buy",
        "Transaction Sold",
        "Transaction Spend",
        "Transaction Revenue",
        "Transaction Fee",
    }
    for row in rows:
        if row.operation in trade_ops and row.status not in {"error", "unsupported"}:
            groups[(row.account or "", row.executed_at)].append(row)

    for (account, executed_at), group in sorted(
        groups.items(), key=lambda item: (item[0][1] or datetime.min, item[0][0])
    ):
        buys = [r for r in group if r.operation == "Transaction Buy"]
        spends = [r for r in group if r.operation == "Transaction Spend"]
        solds = [r for r in group if r.operation == "Transaction Sold"]
        revenues = [r for r in group if r.operation == "Transaction Revenue"]
        fees = [r for r in group if r.operation == "Transaction Fee"]
        source_rows = sorted(r.index for r in group)

        if buys:
            ambiguous = len(buys) != 1 or len(spends) != 1 or len(fees) > 1
            if ambiguous:
                for row in group:
                    _add_decision(row, "trade_pairing_ambiguous")
                events.append(
                    _trade_event(
                        "BUY",
                        account,
                        executed_at,
                        source_rows,
                        group,
                        status="needs_user_decision",
                        pairing_method="ambiguous_timestamp_group",
                        pairing_ambiguous=True,
                        decision_codes=["trade_pairing_ambiguous"],
                    )
                )
                continue
            buy = buys[0]
            spend = spends[0]
            assert buy.change is not None and spend.change is not None
            legs = [
                _leg("in", "base", buy.coin or "", buy.change),
                _leg("out", "settlement", spend.coin or "", spend.change),
            ]
            if fees:
                fee = fees[0]
                assert fee.change is not None
                legs.append(_leg("out", "fee", fee.coin or "", fee.change))
            price = abs(spend.change) / abs(buy.change) if buy.change else None
            events.append(
                _trade_event(
                    "BUY",
                    account,
                    executed_at,
                    source_rows,
                    group,
                    status="classified",
                    pairing_method="single_timestamp_group",
                    pairing_ambiguous=False,
                    legs=legs,
                    extra={
                        "base_coin": buy.coin,
                        "base_quantity": _decimal_text(abs(buy.change)),
                        "settlement_coin": spend.coin,
                        "settlement_quantity": _decimal_text(abs(spend.change)),
                        "fee_coin": fees[0].coin if fees else None,
                        "fee_quantity": (
                            _decimal_text(abs(fees[0].change)) if fees and fees[0].change else None
                        ),
                        "implied_settlement_per_base": _decimal_text(price),
                        "fee_ratio_to_base": (
                            _decimal_text(abs(fees[0].change) / abs(buy.change))
                            if fees and fees[0].change and buy.change
                            else None
                        ),
                    },
                )
            )
            continue

        if solds or revenues:
            paired, pairing_method = _pair_sells(solds, revenues)
            if paired is None:
                for row in group:
                    _add_decision(row, "sell_pairing_ambiguous")
                events.append(
                    _trade_event(
                        "SELL",
                        account,
                        executed_at,
                        source_rows,
                        group,
                        status="needs_user_decision",
                        pairing_method=pairing_method,
                        pairing_ambiguous=True,
                        decision_codes=["sell_pairing_ambiguous"],
                    )
                )
                continue
            fee_pairs, fee_method = _pair_fees(paired, fees)
            if fee_pairs is None:
                for row in group:
                    _add_decision(row, "sell_pairing_ambiguous")
                events.append(
                    _trade_event(
                        "SELL",
                        account,
                        executed_at,
                        source_rows,
                        group,
                        status="needs_user_decision",
                        pairing_method=f"{pairing_method};{fee_method}",
                        pairing_ambiguous=True,
                        decision_codes=["sell_pairing_ambiguous"],
                    )
                )
                continue
            for (sold, revenue), fee in zip(paired, fee_pairs, strict=True):
                assert sold.change is not None and revenue.change is not None
                legs = [
                    _leg("out", "base", sold.coin or "", sold.change),
                    _leg("in", "settlement", revenue.coin or "", revenue.change),
                ]
                if fee is not None and fee.change is not None:
                    legs.append(_leg("out", "fee", fee.coin or "", fee.change))
                price = abs(revenue.change) / abs(sold.change) if sold.change else None
                pair_rows = [sold.index, revenue.index]
                if fee is not None:
                    pair_rows.append(fee.index)
                pair_rows.sort()
                referral_rows = sorted(
                    r.index
                    for r in rows
                    if r.operation == "Referral Commission"
                    and r.executed_at == executed_at
                    and r.account == account
                )
                events.append(
                    _trade_event(
                        "SELL",
                        account,
                        executed_at,
                        pair_rows,
                        [sold, revenue, *([fee] if fee else [])],
                        status="classified",
                        pairing_method=(
                            f"{pairing_method};{fee_method}"
                            if len(paired) > 1
                            else "single_timestamp_group"
                        ),
                        pairing_ambiguous=False,
                        legs=legs,
                        extra={
                            "base_coin": sold.coin,
                            "base_quantity": _decimal_text(abs(sold.change)),
                            "settlement_coin": revenue.coin,
                            "settlement_quantity": _decimal_text(abs(revenue.change)),
                            "fee_coin": fee.coin if fee else None,
                            "fee_quantity": (
                                _decimal_text(abs(fee.change)) if fee and fee.change else None
                            ),
                            "implied_settlement_per_base": _decimal_text(price),
                            "related_reward_rows": referral_rows,
                        },
                    )
                )
            continue

        # Remaining standalone trade-leg rows (e.g. orphan Fee/Spend/Revenue)
        if spends or revenues or fees:
            for row in group:
                _add_decision(row, "trade_pairing_ambiguous")
            events.append(
                _trade_event(
                    "TRADE_GROUP",
                    account,
                    executed_at,
                    source_rows,
                    group,
                    status="needs_user_decision",
                    pairing_method="orphan_trade_leg",
                    pairing_ambiguous=True,
                    decision_codes=["trade_pairing_ambiguous"],
                )
            )
    return events


def _trade_event(
    kind: str,
    account: str,
    executed_at: datetime | None,
    source_rows: list[int],
    rows: list[ParsedBinanceRow],
    *,
    status: str,
    pairing_method: str,
    pairing_ambiguous: bool,
    legs: list[dict] | None = None,
    decision_codes: list[str] | None = None,
    extra: dict | None = None,
) -> dict:
    group_id = _event_group_id(kind, source_rows)
    for row in rows:
        if row.event_group_id is None:
            row.event_group_id = group_id
    event = {
        "event_group_id": group_id,
        "kind": kind,
        "status": status,
        "executed_at": executed_at.isoformat() if executed_at else None,
        "executed_at_end": None,
        "account": account or None,
        "source_rows": source_rows,
        "legs": legs
        or [
            _leg(
                "in" if (row.change or Decimal(0)) > 0 else "out",
                "unknown",
                row.coin or "",
                row.change or Decimal(0),
            )
            for row in rows
            if row.coin and row.change is not None
        ],
        "pairing": {
            "method": pairing_method,
            "ambiguous": pairing_ambiguous,
        },
        "decision_codes": decision_codes or [],
        "warnings": sorted({warning for row in rows for warning in row.warnings}),
    }
    if extra:
        event.update(extra)
    return event


def _build_small_asset_events(rows: list[ParsedBinanceRow]) -> tuple[list[dict], list[dict]]:
    """Build Small Asset Exchange events from verified Remark+BNB row pairs.

    A pair is valid only when account/time/Remark agree, there is exactly one
    negative source token row and one positive BNB row, and the Remark names
    the source token (``<COIN> to BNB``).  Invalid groups stay ambiguous and
    require explicit user resolution; they are never silently treated as SWAP.
    """
    events: list[dict] = []
    pairing_notes: list[dict] = []
    small_assets = [
        r
        for r in rows
        if r.operation == "Small Assets Exchange BNB" and r.status not in {"error", "unsupported"}
    ]
    groups: dict[tuple[str, datetime | None, str], list[ParsedBinanceRow]] = defaultdict(list)
    for row in small_assets:
        groups[(row.account or "", row.executed_at, row.remark_safe or "")].append(row)
    for (account, executed_at, remark), group in sorted(
        groups.items(),
        key=lambda item: (
            item[0][1] or datetime.min,
            item[0][0],
            item[0][2],
            min(r.index for r in item[1]),
        ),
    ):
        negatives = [r for r in group if r.change is not None and r.change < 0]
        positives = [r for r in group if r.change is not None and r.change > 0]
        source_rows = sorted(r.index for r in group)
        valid = False
        out_row: ParsedBinanceRow | None = None
        in_row: ParsedBinanceRow | None = None
        if (
            len(group) == 2
            and len(negatives) == 1
            and len(positives) == 1
            and negatives[0].coin
            and negatives[0].coin != "BNB"
            and positives[0].coin == "BNB"
            and negatives[0].change is not None
            and positives[0].change is not None
        ):
            match = _SMALL_ASSET_REMARK_RE.fullmatch(remark)
            if match is not None and match.group(1) == negatives[0].coin:
                valid = True
                out_row, in_row = negatives[0], positives[0]
        group_id = _event_group_id("SMALL_ASSET_EXCHANGE", source_rows)
        for row in group:
            row.event_group_id = group_id
        if valid and out_row is not None and in_row is not None:
            assert out_row.change is not None and in_row.change is not None
            events.append(
                {
                    "event_group_id": group_id,
                    "kind": "SMALL_ASSET_EXCHANGE",
                    "status": "classified",
                    "executed_at": executed_at.isoformat() if executed_at else None,
                    "executed_at_end": None,
                    "account": account or None,
                    "source_rows": source_rows,
                    "legs": [
                        _leg("out", "small_asset_out", out_row.coin or "", out_row.change),
                        _leg("in", "small_asset_in", in_row.coin or "", in_row.change),
                    ],
                    "pairing": {"method": "remark_bnb_pair", "ambiguous": False},
                    "decision_codes": [],
                    "warnings": [],
                    "remark_safe": remark or None,
                    "source_coin": out_row.coin,
                    "source_quantity": _decimal_text(abs(out_row.change)),
                    "bnb_quantity": _decimal_text(abs(in_row.change)),
                    "source_row_index": out_row.index,
                    "bnb_row_index": in_row.index,
                    "valuation_note": (
                        "Small Assets Exchange: doğrulanmış USD değer varsa kaynak WAC'ına "
                        "göre K/Z ve BNB maliyeti; yoksa kaynak miktar/maliyeti orantısal "
                        "kaldırılır, K/Z NULL ve BNB maliyeti bilinmeyen (NULL) kalır."
                    ),
                }
            )
            pairing_notes.append(
                {
                    "event_group_id": group_id,
                    "kind": "SMALL_ASSET_EXCHANGE",
                    "method": "remark_bnb_pair",
                    "ambiguous": False,
                    "source_rows": source_rows,
                    "note": "Small Assets Exchange: Remark + BNB karşı satırı doğrulandı.",
                }
            )
        else:
            for row in group:
                _add_decision(row, "small_asset_pairing_ambiguous")
            events.append(
                {
                    "event_group_id": group_id,
                    "kind": "SMALL_ASSET_EXCHANGE",
                    "status": "needs_user_decision",
                    "executed_at": executed_at.isoformat() if executed_at else None,
                    "executed_at_end": None,
                    "account": account or None,
                    "source_rows": source_rows,
                    "legs": [
                        _leg(
                            "in" if (r.change or 0) > 0 else "out",
                            "small_asset_in" if (r.change or 0) > 0 else "small_asset_out",
                            r.coin or "",
                            r.change or Decimal(0),
                        )
                        for r in group
                        if r.coin and r.change is not None
                    ],
                    "pairing": {"method": "remark_bnb_pair", "ambiguous": True},
                    "decision_codes": ["small_asset_pairing_ambiguous"],
                    "warnings": [],
                    "remark_safe": remark or None,
                }
            )
            pairing_notes.append(
                {
                    "event_group_id": group_id,
                    "kind": "SMALL_ASSET_EXCHANGE",
                    "method": "remark_bnb_pair",
                    "ambiguous": True,
                    "source_rows": source_rows,
                    "note": (
                        "Small Assets Exchange: Remark/BNB karşı satırı doğrulanamadı; "
                        "kullanıcı kararı gerekir."
                    ),
                }
            )
    return events, pairing_notes


def _build_reward_events(rows: list[ParsedBinanceRow]) -> list[dict]:
    """Preserve each REWARD source row as its own event (no fee netting)."""
    events: list[dict] = []
    for row in rows:
        if row.classification != "REWARD" or row.status in {"error", "unsupported"}:
            continue
        source_rows = [row.index]
        group_id = _event_group_id("REWARD", source_rows)
        row.event_group_id = group_id
        assert row.change is not None
        events.append(
            {
                "event_group_id": group_id,
                "kind": "REWARD",
                "status": "classified",
                "executed_at": row.executed_at.isoformat() if row.executed_at else None,
                "executed_at_end": None,
                "account": row.account,
                "source_rows": source_rows,
                "legs": [
                    _leg(
                        "in",
                        "reward",
                        row.coin or "",
                        row.change,
                    )
                ],
                "pairing": {"method": "single_source_row", "ambiguous": False},
                "decision_codes": [],
                "warnings": [],
                "operation": row.operation,
                "reward_category": row.reward_category,
                "reward_coin": row.coin,
                "reward_quantity": _decimal_text(abs(row.change)),
                "row_index": row.index,
                "valuation_note": (
                    "Ödül: doğrulanmış USD fiyatı veya açık kullanıcı değerlemesi gerekir; "
                    "otomatik sıfır maliyet kullanılamaz."
                ),
            }
        )
    return events


def _build_swap_events(rows: list[ParsedBinanceRow]) -> tuple[list[dict], list[dict]]:
    events: list[dict] = []
    pairing_notes: list[dict] = []
    converts = [
        r
        for r in rows
        if r.operation == "Binance Convert" and r.status not in {"error", "unsupported"}
    ]
    converts.sort(key=lambda r: (r.account or "", r.executed_at or datetime.min, r.index))
    clusters: list[list[ParsedBinanceRow]] = []
    for row in converts:
        if not clusters:
            clusters.append([row])
            continue
        current = clusters[-1]
        prev = current[-1]
        same_account = (row.account or "") == (prev.account or "")
        close_in_time = (
            row.executed_at is not None
            and prev.executed_at is not None
            and abs((row.executed_at - prev.executed_at).total_seconds()) <= 5
        )
        if same_account and close_in_time:
            current.append(row)
        else:
            clusters.append([row])

    for cluster in clusters:
        negatives = [r for r in cluster if r.change is not None and r.change < 0]
        positives = [r for r in cluster if r.change is not None and r.change > 0]
        source_rows = sorted(r.index for r in cluster)
        account = cluster[0].account
        start = cluster[0].executed_at
        end = cluster[-1].executed_at
        group_id = _event_group_id("SWAP", source_rows)
        for row in cluster:
            row.event_group_id = group_id
        if len(negatives) == 1 and len(positives) == 1:
            out_row, in_row = negatives[0], positives[0]
            assert out_row.change is not None and in_row.change is not None
            code = "convert_valuation_not_1to1"
            for row in cluster:
                _add_decision(row, code)
            events.append(
                {
                    "event_group_id": group_id,
                    "kind": "SWAP",
                    "status": "needs_user_decision",
                    "executed_at": start.isoformat() if start else None,
                    "executed_at_end": end.isoformat() if end else None,
                    "account": account or None,
                    "source_rows": source_rows,
                    "legs": [
                        _leg("out", "swap_out", out_row.coin or "", out_row.change),
                        _leg("in", "swap_in", in_row.coin or "", in_row.change),
                    ],
                    "pairing": {"method": "single_convert_cluster", "ambiguous": False},
                    "decision_codes": [code],
                    "warnings": [],
                    "out_coin": out_row.coin,
                    "out_quantity": _decimal_text(abs(out_row.change)),
                    "in_coin": in_row.coin,
                    "in_quantity": _decimal_text(abs(in_row.change)),
                    "out_row_index": out_row.index,
                    "in_row_index": in_row.index,
                    "valuation_note": (
                        "Tek bacak çifti belirgin; ancak değerleme 1:1 varsayılmaz, "
                        "kullanıcı/doğrulanmış fiyat kararı gerekir."
                    ),
                }
            )
            pairing_notes.append(
                {
                    "event_group_id": group_id,
                    "kind": "SWAP",
                    "method": "single_convert_cluster",
                    "ambiguous": False,
                    "source_rows": source_rows,
                    "note": (
                        "Tek kaynak/hedef bacağı var; eşleştirme belirgin, "
                        "değerleme kararı gerekli."
                    ),
                }
            )
        elif len(negatives) >= 1 and len(positives) >= 1:
            code = "convert_pairing_ambiguous"
            for row in cluster:
                _add_decision(row, code)
            events.append(
                {
                    "event_group_id": group_id,
                    "kind": "SWAP",
                    "status": "needs_user_decision",
                    "executed_at": start.isoformat() if start else None,
                    "executed_at_end": end.isoformat() if end else None,
                    "account": account or None,
                    "source_rows": source_rows,
                    "legs": [
                        _leg(
                            "in" if (r.change or 0) > 0 else "out",
                            "swap_in" if (r.change or 0) > 0 else "swap_out",
                            r.coin or "",
                            r.change or Decimal(0),
                        )
                        for r in cluster
                        if r.coin and r.change is not None
                    ],
                    "pairing": {"method": "multi_leg_convert_cluster", "ambiguous": True},
                    "decision_codes": [code],
                    "warnings": [],
                    "valuation_note": (
                        "Aynı kümede birden fazla kaynak/hedef bacağı var; dosyada eşleştirme "
                        "anahtarı yok, kullanıcı eşleştirmesi gerekir."
                    ),
                }
            )
            pairing_notes.append(
                {
                    "event_group_id": group_id,
                    "kind": "SWAP",
                    "method": "multi_leg_convert_cluster",
                    "ambiguous": True,
                    "source_rows": source_rows,
                    "note": (
                        "Binance Convert: çoklu kaynak/hedef bacakları aynı saniyelerde; "
                        "eşleştirme kullanıcı kararı gerektirir."
                    ),
                }
            )
        else:
            code = "convert_incomplete_group"
            for row in cluster:
                _add_decision(row, code)
            events.append(
                {
                    "event_group_id": group_id,
                    "kind": "SWAP",
                    "status": "needs_user_decision",
                    "executed_at": start.isoformat() if start else None,
                    "executed_at_end": end.isoformat() if end else None,
                    "account": account or None,
                    "source_rows": source_rows,
                    "legs": [
                        _leg(
                            "in" if (r.change or 0) > 0 else "out",
                            "unknown",
                            r.coin or "",
                            r.change or Decimal(0),
                        )
                        for r in cluster
                        if r.coin and r.change is not None
                    ],
                    "pairing": {"method": "incomplete_convert_cluster", "ambiguous": True},
                    "decision_codes": [code],
                    "warnings": [],
                }
            )
            pairing_notes.append(
                {
                    "event_group_id": group_id,
                    "kind": "SWAP",
                    "method": "incomplete_convert_cluster",
                    "ambiguous": True,
                    "source_rows": source_rows,
                    "note": "Binance Convert tek taraflı/eksik; kullanıcı kararı gerekir.",
                }
            )
    return events, pairing_notes


def _build_migration_events(rows: list[ParsedBinanceRow]) -> tuple[list[dict], list[dict]]:
    events: list[dict] = []
    pairing_notes: list[dict] = []
    recoveries = sorted(
        [r for r in rows if r.classification == "TOKEN_MIGRATION_OUT"],
        key=lambda r: (r.executed_at or datetime.min, r.index),
    )
    distributions = sorted(
        [r for r in rows if r.classification == "TOKEN_MIGRATION_IN"],
        key=lambda r: (r.executed_at or datetime.min, r.index),
    )
    used: set[int] = set()
    for recovery in recoveries:
        candidate = next(
            (
                row
                for row in distributions
                if row.index not in used
                and row.executed_at is not None
                and recovery.executed_at is not None
                and row.executed_at >= recovery.executed_at
            ),
            None,
        )
        if candidate is None:
            candidate = next((row for row in distributions if row.index not in used), None)
        if candidate is None:
            source_rows = [recovery.index]
            group_id = _event_group_id("TOKEN_MIGRATION", source_rows)
            recovery.event_group_id = group_id
            events.append(
                {
                    "event_group_id": group_id,
                    "kind": "TOKEN_MIGRATION",
                    "status": "needs_user_decision",
                    "executed_at": recovery.executed_at.isoformat()
                    if recovery.executed_at
                    else None,
                    "executed_at_end": None,
                    "account": recovery.account,
                    "source_rows": source_rows,
                    "legs": [
                        _leg(
                            "out",
                            "migration_out",
                            recovery.coin or "",
                            recovery.change or Decimal(0),
                        )
                    ],
                    "pairing": {"method": "unpaired", "ambiguous": True},
                    "decision_codes": ["token_migration_confirmation_required"],
                    "warnings": ["Eşleşen Token Swap dağıtımı bulunamadı."],
                    "out_row_index": recovery.index,
                    "in_row_index": None,
                }
            )
            pairing_notes.append(
                {
                    "event_group_id": group_id,
                    "kind": "TOKEN_MIGRATION",
                    "method": "unpaired",
                    "ambiguous": True,
                    "source_rows": source_rows,
                    "note": "Asset Recovery için eşleşen dağıtım yok.",
                }
            )
            continue
        used.add(candidate.index)
        source_rows = sorted([recovery.index, candidate.index])
        group_id = _event_group_id("TOKEN_MIGRATION", source_rows)
        recovery.event_group_id = group_id
        candidate.event_group_id = group_id
        events.append(
            {
                "event_group_id": group_id,
                "kind": "TOKEN_MIGRATION",
                "status": "needs_user_decision",
                "executed_at": recovery.executed_at.isoformat() if recovery.executed_at else None,
                "executed_at_end": candidate.executed_at.isoformat()
                if candidate.executed_at
                else None,
                "account": recovery.account or candidate.account,
                "source_rows": source_rows,
                "legs": [
                    _leg(
                        "out",
                        "migration_out",
                        recovery.coin or "",
                        recovery.change or Decimal(0),
                    ),
                    _leg(
                        "in",
                        "migration_in",
                        candidate.coin or "",
                        candidate.change or Decimal(0),
                    ),
                ],
                "pairing": {"method": "chronological_proposal", "ambiguous": False},
                "decision_codes": ["token_migration_confirmation_required"],
                "warnings": [
                    "Token migration eşleşmesi öneridir; kullanıcı onayı olmadan aktarılmaz."
                ],
                "out_row_index": recovery.index,
                "in_row_index": candidate.index,
            }
        )
        pairing_notes.append(
            {
                "event_group_id": group_id,
                "kind": "TOKEN_MIGRATION",
                "method": "chronological_proposal",
                "ambiguous": False,
                "source_rows": source_rows,
                "note": f"Öneri: {recovery.coin} → {candidate.coin}; kullanıcı onayı gerekli.",
            }
        )
    for row in distributions:
        if row.index in used:
            continue
        source_rows = [row.index]
        group_id = _event_group_id("TOKEN_MIGRATION", source_rows)
        row.event_group_id = group_id
        events.append(
            {
                "event_group_id": group_id,
                "kind": "TOKEN_MIGRATION",
                "status": "needs_user_decision",
                "executed_at": row.executed_at.isoformat() if row.executed_at else None,
                "executed_at_end": None,
                "account": row.account,
                "source_rows": source_rows,
                "legs": [
                    _leg(
                        "in",
                        "migration_in",
                        row.coin or "",
                        row.change or Decimal(0),
                    )
                ],
                "pairing": {"method": "unpaired", "ambiguous": True},
                "decision_codes": ["token_migration_confirmation_required"],
                "warnings": ["Eşleşen Asset Recovery kaydı bulunamadı."],
                "out_row_index": None,
                "in_row_index": row.index,
            }
        )
        pairing_notes.append(
            {
                "event_group_id": group_id,
                "kind": "TOKEN_MIGRATION",
                "method": "unpaired",
                "ambiguous": True,
                "source_rows": source_rows,
                "note": "Token Swap dağıtımı için eşleşen Asset Recovery yok.",
            }
        )
    return events, pairing_notes


def _build_dual_investment_events(rows: list[ParsedBinanceRow]) -> tuple[list[dict], list[dict]]:
    """Build audited pending DI/Dual Savings events; never produce ledger effects."""
    events: list[dict] = []
    pending_items: list[dict] = []
    relevant = [
        row
        for row in rows
        if row.operation in _DUAL_INVESTMENT_OPS or row.operation == _DUAL_SAVINGS_OP
        if row.status not in {"error", "unsupported"} and row.change is not None
    ]
    by_coin: dict[str, list[ParsedBinanceRow]] = defaultdict(list)
    for row in relevant:
        if row.coin:
            by_coin[row.coin].append(row)

    def _next_settlement(
        subscription: ParsedBinanceRow, settlements: list[ParsedBinanceRow], used: set[int]
    ) -> ParsedBinanceRow | None:
        for settlement in settlements:
            if settlement.index in used or not settlement.executed_at:
                continue
            if not subscription.executed_at:
                continue
            if (
                settlement.executed_at > subscription.executed_at
                or (
                    settlement.executed_at == subscription.executed_at
                    and settlement.index > subscription.index
                )
            ):
                return settlement
        return None

    def _nearest_ds(
        settlement: ParsedBinanceRow | None,
        dual_savings: list[ParsedBinanceRow],
        used: set[int],
    ) -> ParsedBinanceRow | None:
        if settlement is None or settlement.executed_at is None:
            return None
        candidates = []
        for row in dual_savings:
            if row.index in used or row.executed_at is None:
                continue
            delta = row.executed_at - settlement.executed_at
            if timedelta(0) <= delta <= timedelta(hours=24):
                candidates.append((row.executed_at, row.index, row))
        if not candidates:
            return None
        candidates.sort(key=lambda item: (item[0], item[1]))
        return candidates[0][2]

    def _register_event(
        coin: str,
        group_rows: list[ParsedBinanceRow],
        *,
        pending_kind: str,
        pending_status: str,
        pairing_method: str,
        ambiguous: bool,
        principal: Decimal | None,
        settlement: Decimal | None,
        yield_qty: Decimal | None,
        note: str,
    ) -> None:
        ordered = sorted(
            group_rows, key=lambda item: (item.executed_at or datetime.min, item.index)
        )
        source_rows = sorted(row.index for row in ordered)
        group_id = _event_group_id("DUAL_INVESTMENT_PENDING", source_rows)
        source_keys = "|".join(
            sorted(row.source_event_candidate_key or "" for row in ordered)
        )
        candidate_key = hashlib.sha256(
            f"{pending_kind}|{coin}|{source_keys}".encode()
        ).hexdigest()
        raw_net = sum((row.change for row in ordered if row.change is not None), Decimal(0))
        legs = []
        for row in ordered:
            role = {
                "Dual Investment - Subscription": "dual_investment_subscription",
                "Dual Investment - Settlement": "dual_investment_settlement",
                "Dual Savings Settlement": "dual_savings_settlement",
            }.get(row.operation or "", "pending")
            direction = "in" if (row.change or Decimal(0)) > 0 else "out"
            legs.append(_leg(direction, role, row.coin or "", row.change or Decimal(0)))
        for row in ordered:
            row.event_group_id = group_id
            row.status = pending_status
            row.ledger_effect = PENDING_REVIEW_LEDGER_EFFECT
            row.decision_codes = []
        executed_values = [row.executed_at for row in ordered if row.executed_at]
        event = {
            "event_group_id": group_id,
            "kind": "DUAL_INVESTMENT_PENDING",
            "status": pending_status,
            "pending_status": pending_status,
            "pending_kind": pending_kind,
            "candidate_key": candidate_key,
            "executed_at": min(executed_values).isoformat() if executed_values else None,
            "executed_at_end": max(executed_values).isoformat() if executed_values else None,
            "account": " / ".join(sorted({row.account or "" for row in ordered if row.account}))
            or None,
            "source_rows": source_rows,
            "legs": legs,
            "pairing": {"method": pairing_method, "ambiguous": ambiguous},
            "decision_codes": [],
            "warnings": [note],
            "coin": coin,
            "operation": "Dual Investment / Dual Savings",
            "principal_quantity": _decimal_text(principal) if principal is not None else None,
            "settlement_quantity": _decimal_text(settlement)
            if settlement is not None
            else None,
            "yield_quantity": _decimal_text(yield_qty) if yield_qty is not None else None,
            "raw_signed_net": _decimal_text(raw_net) or "0",
            "row_index": ordered[0].index if ordered else None,
            "quantity": _decimal_text(abs(ordered[0].change or Decimal(0)))
            if ordered
            else None,
        }
        events.append(event)
        pending_items.append(
            {
                "event_group_id": group_id,
                "candidate_key": candidate_key,
                "kind": pending_kind,
                "pending_kind": pending_kind,
                "pending_status": pending_status,
                "coin": coin,
                "executed_at": event["executed_at"],
                "executed_at_end": event["executed_at_end"],
                "account": event["account"],
                "source_rows": source_rows,
                "principal_quantity": event["principal_quantity"],
                "settlement_quantity": event["settlement_quantity"],
                "yield_quantity": event["yield_quantity"],
                "raw_signed_net": event["raw_signed_net"],
                "amount_invariant_checked": pending_kind == "candidate_cycle",
                "amount_invariant_matches": pending_kind == "candidate_cycle",
                "note": note,
                "ledger_effect": PENDING_REVIEW_LEDGER_EFFECT,
            }
        )

    for coin in sorted(by_coin):
        coin_rows = by_coin[coin]
        subscriptions = sorted(
            [r for r in coin_rows if r.operation == "Dual Investment - Subscription"],
            key=lambda r: (r.executed_at or datetime.min, r.index),
        )
        settlements = sorted(
            [r for r in coin_rows if r.operation == "Dual Investment - Settlement"],
            key=lambda r: (r.executed_at or datetime.min, r.index),
        )
        dual_savings = sorted(
            [r for r in coin_rows if r.operation == _DUAL_SAVINGS_OP],
            key=lambda r: (r.executed_at or datetime.min, r.index),
        )
        used_sets: set[int] = set()
        used_ds: set[int] = set()

        for subscription in subscriptions:
            settlement = _next_settlement(subscription, settlements, used_sets)
            if settlement is None:
                _register_event(
                    coin,
                    [subscription],
                    pending_kind="open_subscription",
                    pending_status=PENDING_UNRESOLVED_STATUS,
                    pairing_method="unpaired_subscription",
                    ambiguous=True,
                    principal=abs(subscription.change or Decimal(0)),
                    settlement=None,
                    yield_qty=None,
                    note=(
                        "DI anahtar eşleşmesi yok; açık subscription adayı olarak pending "
                        "audit'te tutuluyor; ledger kaydı üretilmedi."
                    ),
                )
                continue
            used_sets.add(settlement.index)
            ds_row = _nearest_ds(settlement, dual_savings, used_ds)
            if ds_row is not None:
                used_ds.add(ds_row.index)
            group_rows = [subscription, settlement, *([ds_row] if ds_row else [])]
            principal = abs(subscription.change or Decimal(0))
            gross = abs(settlement.change or Decimal(0))
            yield_qty = abs(ds_row.change or Decimal(0)) if ds_row else None
            invariant_ok = ds_row is not None and yield_qty is not None and (
                principal + yield_qty == gross
            )
            if invariant_ok:
                _register_event(
                    coin,
                    group_rows,
                    pending_kind="candidate_cycle",
                    pending_status=PENDING_CANDIDATE_STATUS,
                    pairing_method="chronological_fifo_amount_invariant",
                    ambiguous=False,
                    principal=principal,
                    settlement=gross,
                    yield_qty=yield_qty,
                    note=(
                        "Aday DI/Dual Savings çevrimi: yalnız miktar tutarlılığı doğrulandı; "
                        "ürün ilişkisi ve hesap mapping'i onayı bekliyor; principal/yield "
                        "ledger kaydı üretilmedi."
                    ),
                )
            else:
                _register_event(
                    coin,
                    group_rows,
                    pending_kind="anomaly",
                    pending_status=PENDING_UNRESOLVED_STATUS,
                    pairing_method="chronological_fifo_invariant_mismatch",
                    ambiguous=True,
                    principal=principal,
                    settlement=gross,
                    yield_qty=yield_qty,
                    note=(
                        "DI/Dual Savings aday grubunda miktar değişmezi sağlanmıyor; "
                        "otomatik principal/yield veya gelir kaydı yapılmadı."
                    ),
                )

        for settlement in settlements:
            if settlement.index in used_sets:
                continue
            ds_row = _nearest_ds(settlement, dual_savings, used_ds)
            if ds_row is not None:
                used_ds.add(ds_row.index)
            group_rows = [settlement, *([ds_row] if ds_row else [])]
            _register_event(
                coin,
                group_rows,
                pending_kind="unmatched_settlement",
                pending_status=PENDING_UNRESOLVED_STATUS,
                pairing_method="unmatched_settlement",
                ambiguous=True,
                principal=None,
                settlement=abs(settlement.change or Decimal(0)),
                yield_qty=abs(ds_row.change or Decimal(0)) if ds_row else None,
                note=(
                    "DI settlement öncesi eşleşen subscription CSV'de yok; principal/yield "
                    "ayrımı kullanıcı kararı gerektiriyor; ledger kaydı üretilmedi."
                ),
            )

        for ds_row in dual_savings:
            if ds_row.index in used_ds:
                continue
            _register_event(
                coin,
                [ds_row],
                pending_kind="unmatched_dual_savings",
                pending_status=PENDING_UNRESOLVED_STATUS,
                pairing_method="unmatched_dual_savings",
                ambiguous=True,
                principal=None,
                settlement=None,
                yield_qty=abs(ds_row.change or Decimal(0)),
                note=(
                    "Dual Savings Settlement satırı bir DI çevrimiyle eşleşmedi; pending "
                    "audit'te karar bekliyor; ledger kaydı üretilmedi."
                ),
            )
    return events, pending_items


def _build_transfer_and_internal_events(rows: list[ParsedBinanceRow]) -> list[dict]:
    events: list[dict] = []
    for row in rows:
        if row.operation == "Thirdparty Wallet Transfer" and row.status not in {
            "error",
            "unsupported",
        }:
            source_rows = [row.index]
            group_id = _event_group_id("ASSET_TRANSFER", source_rows)
            row.event_group_id = group_id
            assert row.change is not None
            direction = "in" if row.change > 0 else "out"
            events.append(
                {
                    "event_group_id": group_id,
                    "kind": "ASSET_TRANSFER",
                    "status": "needs_user_decision",
                    "executed_at": row.executed_at.isoformat() if row.executed_at else None,
                    "executed_at_end": None,
                    "account": row.account,
                    "source_rows": source_rows,
                    "legs": [
                        _leg(
                            direction,
                            "transfer_in" if direction == "in" else "transfer_out",
                            row.coin or "",
                            row.change,
                        )
                    ],
                    "pairing": {"method": "single_source_row", "ambiguous": False},
                    "decision_codes": ["transfer_counterparty_decision_required"],
                    "warnings": [
                        "Thirdparty transfer alım/satım sayılmaz; karşı taraf/IBKR eşleşmesi "
                        "ve maliyet tabanı kullanıcı onayı gerektirir."
                    ],
                    "identity_strength": row.identity_strength,
                    "row_index": row.index,
                    "direction": direction,
                    "coin": row.coin,
                    "quantity": _decimal_text(abs(row.change)),
                }
            )

    spot_funding = [
        r
        for r in rows
        if r.operation == "Transfer Between Spot and Funding"
        and r.status not in {"error", "unsupported"}
    ]
    by_time: dict[tuple[datetime | None, str], list[ParsedBinanceRow]] = defaultdict(list)
    for row in spot_funding:
        by_time[(row.executed_at, row.coin or "")].append(row)
    for (executed_at, coin), group in sorted(
        by_time.items(), key=lambda item: (item[0][0] or datetime.min, item[0][1])
    ):
        source_rows = sorted(r.index for r in group)
        accounts = {r.account for r in group}
        valid_pair = (
            len(group) == 2
            and accounts == {"Spot", "Funding"}
            and all(r.change is not None for r in group)
            and sum((r.change or Decimal(0)) for r in group) == 0
        )
        if valid_pair:
            group_id = _event_group_id("INTERNAL_TRANSFER", source_rows)
            for row in group:
                row.event_group_id = group_id
            events.append(
                {
                    "event_group_id": group_id,
                    "kind": "INTERNAL_TRANSFER",
                    "status": "internal_no_ledger",
                    "executed_at": executed_at.isoformat() if executed_at else None,
                    "executed_at_end": None,
                    "account": "Spot ↔ Funding",
                    "source_rows": source_rows,
                    "legs": [
                        _leg(
                            "in" if (r.change or 0) > 0 else "out",
                            "internal_transfer",
                            coin,
                            r.change or Decimal(0),
                        )
                        for r in group
                    ],
                    "pairing": {"method": "same_timestamp_opposite_account", "ambiguous": False},
                    "decision_codes": [],
                    "warnings": [
                        "Tek Binance portföy hesabında Spot↔Funding iç transfer olarak "
                        "ledger dışı bırakıldı (net etki sıfır)."
                    ],
                }
            )
        else:
            for row in group:
                _add_decision(row, "spot_funding_pairing_ambiguous")
            group_id = _event_group_id("INTERNAL_TRANSFER", source_rows)
            for row in group:
                row.event_group_id = group_id
            events.append(
                {
                    "event_group_id": group_id,
                    "kind": "INTERNAL_TRANSFER",
                    "status": "needs_user_decision",
                    "executed_at": executed_at.isoformat() if executed_at else None,
                    "executed_at_end": None,
                    "account": "Spot/Funding",
                    "source_rows": source_rows,
                    "legs": [
                        _leg(
                            "in" if (r.change or 0) > 0 else "out",
                            "internal_transfer",
                            coin,
                            r.change or Decimal(0),
                        )
                        for r in group
                    ],
                    "pairing": {"method": "spot_funding_pair", "ambiguous": True},
                    "decision_codes": ["spot_funding_pairing_ambiguous"],
                    "warnings": [],
                }
            )
    return events


def _build_coin_reconciliation(rows: list[ParsedBinanceRow]) -> list[dict]:
    stats: dict[str, dict] = {}
    by_coin: dict[str, list[ParsedBinanceRow]] = defaultdict(list)
    for row in rows:
        if not row.coin:
            continue
        by_coin[row.coin].append(row)
    for coin, coin_rows in sorted(by_coin.items()):
        raw_net = sum((r.change for r in coin_rows if r.change is not None), Decimal(0))
        included_rows = [
            r
            for r in coin_rows
            if r.ledger_effect not in {"INTERNAL_NO_LEDGER", PENDING_REVIEW_LEDGER_EFFECT}
            and r.status not in {"error", "unsupported"}
        ]
        pending_rows = [
            r for r in coin_rows if r.ledger_effect == PENDING_REVIEW_LEDGER_EFFECT
        ]
        ledger_net = sum((r.change for r in included_rows if r.change is not None), Decimal(0))
        pending_net = sum((r.change for r in pending_rows if r.change is not None), Decimal(0))
        raw_min, raw_first = _min_chronological_balance(coin_rows)
        ledger_min, ledger_first = _min_chronological_balance(included_rows)
        raw_required = raw_min < 0
        ledger_required = ledger_min < 0
        if ledger_required:
            note = "Kronolojik ledger simülasyonunda negatif bakiye; açılış bakiyesi gerekli."
        elif raw_required:
            note = (
                "Ham CSV'de kronolojik negatif bakiye yalnız iç transfer/eksik geçmiş kaynaklı; "
                "açılış bakiyesi ve kaynak geçmişi kontrol edilmeli."
            )
        elif raw_net == 0 and ledger_net == 0:
            note = "Net sıfır; açılış bakiyesi ihtiyacı ledger simülasyonunda yok."
        elif ledger_net > 0:
            note = "Net pozitif; açılış bakiyesi ihtiyacı ledger simülasyonunda yok."
        else:
            note = "Net negatif; ledger simülasyonunda negatif bakiye var."
        if pending_rows:
            note += (
                f" {len(pending_rows)} pending audit satırı ledger simülasyonuna dahil "
                "edilmedi."
            )
        stats[coin] = {
            "coin": coin,
            "row_count": len(coin_rows),
            "positive_rows": sum(1 for r in coin_rows if (r.change or 0) > 0),
            "negative_rows": sum(1 for r in coin_rows if (r.change or 0) < 0),
            "raw_net_quantity": _decimal_text(raw_net) or "0",
            "raw_net_direction": (
                "positive" if raw_net > 0 else "negative" if raw_net < 0 else "zero"
            ),
            "ledger_net_quantity": _decimal_text(ledger_net) or "0",
            "ledger_net_direction": (
                "positive" if ledger_net > 0 else "negative" if ledger_net < 0 else "zero"
            ),
            "opening_balance_required": raw_required or ledger_required,
            "minimum_opening_quantity": _decimal_text(-ledger_min) if ledger_min < 0 else "0",
            "raw_minimum_opening_quantity": _decimal_text(-raw_min) if raw_min < 0 else "0",
            "raw_opening_balance_required": raw_required,
            "ledger_opening_balance_required": ledger_required,
            "pending_row_count": len(pending_rows),
            "pending_net_quantity": _decimal_text(pending_net) or "0",
            "first_negative_at": ledger_first.isoformat() if ledger_first else None,
            "first_raw_negative_at": raw_first.isoformat() if raw_first else None,
            "note": note,
        }
    return [stats[coin] for coin in sorted(stats)]


def _min_chronological_balance(
    rows: list[ParsedBinanceRow],
) -> tuple[Decimal, datetime | None]:
    ordered = sorted(
        (r for r in rows if r.change is not None),
        key=lambda r: (r.executed_at or datetime.min, r.index),
    )
    balance = Decimal(0)
    minimum = Decimal(0)
    first_at: datetime | None = None
    for row in ordered:
        assert row.change is not None
        balance += row.change
        if balance < minimum:
            minimum = balance
            first_at = row.executed_at
    return minimum, first_at


def _mark_within_file_duplicate_candidates(rows: list[ParsedBinanceRow]) -> None:
    groups: dict[tuple, list[ParsedBinanceRow]] = defaultdict(list)
    for row in rows:
        signature = (
            row.executed_at,
            row.account,
            row.operation,
            row.coin,
            row.change,
            row.source_ref_hash or row.remark_fingerprint or row.remark_safe,
        )
        groups[signature].append(row)
    for group in groups.values():
        if len(group) <= 1:
            continue
        for row in group:
            row.duplicate_kind = (
                "strong_ref_candidate"
                if row.identity_strength == "strong_ref_hash"
                else "content_candidate"
            )


_QUANT_8 = Decimal("0.00000001")


def _quantize8(value: Decimal) -> Decimal:
    return value.quantize(_QUANT_8, rounding=ROUND_HALF_UP)


def _parse_iso_date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value).date().isoformat()
    except ValueError:
        return None


def _annotate_stage3(
    rows: list[ParsedBinanceRow],
    events: list[dict],
    *,
    verified_prices: dict[tuple[str, str], Decimal],
    previous_keys: set[str],
    previous_pending_source_keys: set[str] | None = None,
    previous_pending_candidate_keys: set[str] | None = None,
    previous_pending_groups: dict[str, frozenset[str]] | None = None,
) -> None:
    previous_pending_source_keys = previous_pending_source_keys or set()
    previous_pending_candidate_keys = previous_pending_candidate_keys or set()
    previous_pending_groups = previous_pending_groups or {}
    rows_by_index = {row.index: row for row in rows}
    for event in events:
        kind = event["kind"]
        date_iso = _parse_iso_date(event.get("executed_at"))
        if kind == "SMALL_ASSET_EXCHANGE" and event["status"] == "classified":
            source_coin = event.get("source_coin")
            source_qty_text = event.get("source_quantity")
            price = (
                verified_prices.get((source_coin or "", date_iso or ""))
                if source_coin and date_iso
                else None
            )
            if price is not None and price > 0 and source_qty_text:
                total = _quantize8(Decimal(source_qty_text) * price)
                event["total_value"] = _decimal_text(total)
                event["valuation_method"] = "verified_price"
                event["valuation_status"] = "verified_price"
                event["valuation_required"] = False
            else:
                event["total_value"] = None
                event["valuation_method"] = None
                event["valuation_status"] = "unknown"
                event["valuation_required"] = False
            event["valuation_optional"] = True
        elif kind == "REWARD":
            row = rows_by_index[event["row_index"]]
            assert row is not None
            coin = row.coin or ""
            qty = abs(row.change) if row.change is not None else Decimal(0)
            price = verified_prices.get((coin, date_iso or "")) if date_iso else None
            if price is not None and price > 0 and qty > 0:
                total = _quantize8(price * qty)
                event["total_value"] = _decimal_text(total)
                event["valuation_method"] = "verified_price"
                event["valuation_status"] = "verified_price"
                event["valuation_required"] = False
                event["verified_price"] = _decimal_text(price)
            else:
                event["total_value"] = None
                event["valuation_method"] = None
                event["valuation_status"] = "needs_valuation"
                event["valuation_required"] = True
                event["decision_codes"] = ["reward_valuation_required"]
                event["status"] = "needs_valuation"
                if "reward_valuation_required" not in row.decision_codes:
                    row.decision_codes.append("reward_valuation_required")
                row.status = "needs_valuation"
        elif kind == "SWAP" and "convert_valuation_not_1to1" in event.get("decision_codes", []):
            event["valuation_required"] = True

    for row in rows:
        key = row.source_event_candidate_key
        if key and key in previous_keys:
            row.previous_overlap_kind = "imported"
        elif key and key in previous_pending_source_keys:
            row.previous_overlap_kind = "pending"
        else:
            row.previous_overlap_kind = None
        row.overlap_status = "exact" if row.previous_overlap_kind else "new"

    claimed: set[int] = set()
    for event in events:
        source_rows = event.get("source_rows", [])
        claimed.update(source_rows)
        if event["kind"] == "DUAL_INVESTMENT_PENDING":
            row_keys = {
                rows_by_index[index].source_event_candidate_key
                for index in source_rows
                if rows_by_index.get(index) is not None
                and rows_by_index[index].source_event_candidate_key
            }
            matched_rows = [
                index
                for index in source_rows
                if rows_by_index.get(index) is not None
                and rows_by_index[index].source_event_candidate_key
                in previous_pending_source_keys
            ]
            candidate_match = event.get("candidate_key") in previous_pending_candidate_keys
            exact_group = bool(row_keys) and any(
                group_keys == row_keys for group_keys in previous_pending_groups.values()
            )
            overlaps_previous_group = bool(row_keys) and any(
                bool(row_keys & group_keys) for group_keys in previous_pending_groups.values()
            )
            if candidate_match or exact_group:
                event["overlap_status"] = "already_pending"
                event["overlap_matched_rows"] = list(source_rows)
            elif matched_rows or overlaps_previous_group:
                event["overlap_status"] = "partial"
                event["overlap_matched_rows"] = matched_rows
                if "event_overlap_decision_required" not in event["decision_codes"]:
                    event["decision_codes"].append("event_overlap_decision_required")
                event["warnings"] = [
                    *event.get("warnings", []),
                    "Pending DI/Dual Savings olayı önceki pending audit ile kısmi/çelişkili "
                    "çakışıyor; açık kullanıcı kararı olmadan yeni audit kaydı oluşturulmaz.",
                ]
            else:
                event["overlap_status"] = "new"
                event["overlap_matched_rows"] = []
            continue
        matched_rows = [
            index
            for index in source_rows
            if rows_by_index.get(index) is not None
            and rows_by_index[index].previous_overlap_kind is not None
        ]
        matched_count = len(matched_rows)
        if source_rows and matched_count == len(source_rows):
            event["overlap_status"] = "already_imported"
        elif matched_count:
            event["overlap_status"] = "partial"
            event["overlap_matched_rows"] = matched_rows
            if "event_overlap_decision_required" not in event["decision_codes"]:
                event["decision_codes"].append("event_overlap_decision_required")
            if event["status"] in {"classified", "needs_valuation"}:
                event["status"] = "needs_user_decision"
            for index in source_rows:
                row = rows_by_index.get(index)
                if row is not None and "event_overlap_decision_required" not in row.decision_codes:
                    row.decision_codes.append("event_overlap_decision_required")
        else:
            event["overlap_status"] = "new"
    for row in rows:
        if row.index not in claimed and row.overlap_status == "new":
            row.overlap_status = "new"


def _event_effects(
    event: dict, rows_by_index: dict[int, ParsedBinanceRow]
) -> dict[str, Decimal] | None:
    """Deterministic asset quantity effects for one auto-importable event."""
    kind = event["kind"]
    effects: dict[str, Decimal] = defaultdict(Decimal)

    def _dec(value: object) -> Decimal | None:
        if value is None:
            return None
        try:
            return Decimal(str(value))
        except (InvalidOperation, ValueError):
            return None

    if kind in {"BUY", "SELL"}:
        base_coin = (event.get("base_coin") or "").upper()
        settlement_coin = (event.get("settlement_coin") or "").upper()
        base_qty = _dec(event.get("base_quantity"))
        settlement_qty = _dec(event.get("settlement_quantity"))
        fee_coin = (event.get("fee_coin") or "").upper() or None
        fee_qty = _dec(event.get("fee_quantity")) or Decimal(0)
        if not base_coin or not settlement_coin or base_qty is None or settlement_qty is None:
            return None
        if base_qty <= 0 or settlement_qty <= 0 or fee_qty < 0:
            return None
        if kind == "BUY":
            if fee_coin == base_coin and fee_qty > 0:
                net_base = base_qty - fee_qty
                if net_base <= 0:
                    return None
                effects[base_coin] += net_base
                effects[settlement_coin] -= settlement_qty
            elif fee_coin == settlement_coin and fee_qty > 0:
                effects[base_coin] += base_qty
                effects[settlement_coin] -= settlement_qty + fee_qty
            else:
                effects[base_coin] += base_qty
                effects[settlement_coin] -= settlement_qty
                if fee_coin and fee_qty > 0:
                    effects[fee_coin] -= fee_qty
        else:
            if fee_coin == base_coin and fee_qty > 0:
                effects[base_coin] -= base_qty + fee_qty
                effects[settlement_coin] += settlement_qty
            elif fee_coin == settlement_coin and fee_qty > 0:
                net_settlement = settlement_qty - fee_qty
                if net_settlement <= 0:
                    return None
                effects[base_coin] -= base_qty
                effects[settlement_coin] += net_settlement
            else:
                effects[base_coin] -= base_qty
                effects[settlement_coin] += settlement_qty
                if fee_coin and fee_qty > 0:
                    effects[fee_coin] -= fee_qty
        return {coin: delta for coin, delta in effects.items() if delta != 0}

    if kind == "SWAP":
        out_coin = (event.get("out_coin") or "").upper()
        in_coin = (event.get("in_coin") or "").upper()
        out_qty = _dec(event.get("out_quantity"))
        in_qty = _dec(event.get("in_quantity"))
        if not out_coin or not in_coin or out_qty is None or in_qty is None:
            return None
        if out_qty <= 0 or in_qty <= 0:
            return None
        effects[out_coin] -= out_qty
        effects[in_coin] += in_qty
        return {coin: delta for coin, delta in effects.items() if delta != 0}

    if kind == "SMALL_ASSET_EXCHANGE":
        source_coin = (event.get("source_coin") or "").upper()
        source_qty = _dec(event.get("source_quantity"))
        bnb_qty = _dec(event.get("bnb_quantity"))
        if not source_coin or source_qty is None or bnb_qty is None:
            return None
        if source_qty <= 0 or bnb_qty <= 0:
            return None
        effects[source_coin] -= source_qty
        effects["BNB"] += bnb_qty
        return {coin: delta for coin, delta in effects.items() if delta != 0}

    if kind == "REWARD":
        row = rows_by_index.get(event.get("row_index"))
        if row is None or not row.coin or row.change is None or row.change <= 0:
            return None
        effects[row.coin.upper()] += abs(row.change)
        return dict(effects)

    if kind == "ASSET_TRANSFER":
        row = rows_by_index.get(event.get("row_index"))
        if row is None or not row.coin or row.change is None or row.change <= 0:
            return None
        effects[row.coin.upper()] += abs(row.change)
        return dict(effects)

    return None


def _apply_auto_policy(
    rows: list[ParsedBinanceRow],
    events: list[dict],
    *,
    verified_prices: dict[tuple[str, str], Decimal],
    initial_opening_required: set[str],
    existing_holdings: list[tuple[str, datetime, Decimal]] | None = None,
    existing_cost_known: dict[str, bool] | None = None,
    existing_opening_balance_coins: set[str] | None = None,
    previous_external_transfer_signatures: set[tuple[str, str, Decimal]] | None = None,
    previous_external_transfer_transactions: dict[
        tuple[str, str, Decimal], int
    ] | None = None,
) -> list[dict]:
    """Resolve Binance events automatically without asking per-event questions.

    Importable events stay in the ledger plan; ambiguous/unsupported-value
    events become pending audit rows with their source rows preserved.  No
    price, zero cost or balancing quantity is invented.
    """
    rows_by_index = {row.index: row for row in rows}

    def _event_time(event: dict) -> str:
        return event.get("executed_at") or ""

    def _event_sort_key(event: dict) -> tuple[str, int, str]:
        source_rows = event.get("source_rows") or []
        return (
            _event_time(event),
            min(source_rows) if source_rows else 0,
            event["event_group_id"],
        )

    def _mark_pending(event: dict, *, status: str, reason: str) -> None:
        event["auto_action"] = "pending"
        event["pending_status"] = status
        event["auto_reason"] = reason
        codes = list(event.get("decision_codes") or [])
        if reason not in codes:
            codes.append(reason)
        event["decision_codes"] = codes

    seen_external_signatures = set(previous_external_transfer_signatures or ())
    previous_external_transaction_ids = dict(previous_external_transfer_transactions or {})

    def _event_source_rows(event: dict) -> list[int]:
        return [int(index) for index in event.get("source_rows") or []]

    def _event_pending_rows(event: dict) -> list[int]:
        new_rows = event.get("new_source_rows")
        if new_rows is not None:
            return [int(index) for index in new_rows]
        return _event_source_rows(event)

    for event in events:
        kind = event["kind"]
        source_rows = _event_source_rows(event)
        matched_rows = [
            index
            for index in source_rows
            if index in rows_by_index
            and rows_by_index[index].previous_overlap_kind is not None
        ]
        new_rows = [index for index in source_rows if index not in set(matched_rows)]
        if kind == "DUAL_INVESTMENT_PENDING":
            if event.get("overlap_status") == "already_pending" or (
                matched_rows and not new_rows
            ):
                event["auto_action"] = "already_pending"
                event["auto_reason"] = None
                event["overlap_status"] = "already_pending"
                event["new_source_rows"] = []
            elif matched_rows and new_rows:
                event["auto_action"] = "pending"
                event["pending_status"] = PENDING_EVENT_OVERLAP
                event["auto_reason"] = "event_overlap_decision_required"
                event["overlap_status"] = "partial"
                event["overlap_matched_rows"] = matched_rows
                event["new_source_rows"] = new_rows
            else:
                pending_status = str(
                    event.get("pending_status") or event.get("status") or PENDING_UNRESOLVED_STATUS
                )
                event["auto_action"] = "pending"
                event["pending_status"] = pending_status
                event["auto_reason"] = "dual_investment_pending_audit"
                event["overlap_status"] = "new"
                event["new_source_rows"] = source_rows
            continue
        if matched_rows and not new_rows:
            prior_kinds = {
                rows_by_index[index].previous_overlap_kind
                for index in matched_rows
                if index in rows_by_index
            }
            action = "already_pending" if prior_kinds == {"pending"} else "already_imported"
            event["auto_action"] = action
            event["auto_reason"] = None
            event["overlap_status"] = action
            event["new_source_rows"] = []
            continue
        if matched_rows and new_rows:
            event["auto_action"] = "pending"
            event["pending_status"] = PENDING_EVENT_OVERLAP
            event["auto_reason"] = "event_overlap_decision_required"
            event["overlap_status"] = "partial"
            event["overlap_matched_rows"] = matched_rows
            event["new_source_rows"] = new_rows
            continue
        event["new_source_rows"] = source_rows
        if event.get("overlap_status") == "partial":
            _mark_pending(
                event,
                status=PENDING_EVENT_OVERLAP,
                reason="event_overlap_decision_required",
            )
            continue
        if kind == "INTERNAL_TRANSFER":
            if event.get("decision_codes"):
                _mark_pending(
                    event,
                    status=PENDING_INTERNAL_TRANSFER,
                    reason="spot_funding_pairing_ambiguous",
                )
            else:
                event["auto_action"] = "skip"
                event["auto_reason"] = None
            continue
        if kind in {"BUY", "SELL"}:
            if event.get("decision_codes") or event.get("status") != "classified":
                _mark_pending(
                    event,
                    status=PENDING_TRADE_INVENTORY,
                    reason="trade_pairing_ambiguous",
                )
            else:
                event["auto_action"] = "import"
                event["auto_reason"] = None
            continue
        if kind == "REWARD":
            if (
                event.get("valuation_status") == "verified_price"
                and event.get("total_value")
                and event.get("valuation_method") == "verified_price"
            ):
                event["auto_action"] = "import"
                event["auto_reason"] = None
                event["auto_total_value"] = event.get("total_value")
                event["auto_valuation_method"] = "verified_price"
            else:
                _mark_pending(
                    event,
                    status=PENDING_REWARD_VALUATION,
                    reason="reward_valuation_required",
                )
            continue
        if kind == "SMALL_ASSET_EXCHANGE":
            if event.get("status") != "classified" or event.get("decision_codes"):
                _mark_pending(
                    event,
                    status=PENDING_SMALL_ASSET_PAIRING,
                    reason="small_asset_pairing_ambiguous",
                )
            else:
                event["auto_action"] = "import"
                event["auto_reason"] = None
                if (
                    event.get("valuation_status") == "verified_price"
                    and event.get("total_value")
                ):
                    event["auto_total_value"] = event.get("total_value")
                    event["auto_valuation_method"] = "verified_price"
                else:
                    event["auto_total_value"] = None
                    event["auto_valuation_method"] = None
            continue
        if kind == "SWAP":
            codes = set(event.get("decision_codes") or [])
            if "convert_pairing_ambiguous" in codes:
                _mark_pending(
                    event,
                    status=PENDING_CONVERT_PAIRING,
                    reason="convert_pairing_ambiguous",
                )
                continue
            if "convert_incomplete_group" in codes:
                _mark_pending(
                    event,
                    status=PENDING_CONVERT_INCOMPLETE,
                    reason="convert_incomplete_group",
                )
                continue
            date_iso = _parse_iso_date(event.get("executed_at"))
            total: Decimal | None = None
            if date_iso:
                out_coin = (event.get("out_coin") or "").upper()
                out_qty_raw = event.get("out_quantity")
                in_coin = (event.get("in_coin") or "").upper()
                in_qty_raw = event.get("in_quantity")
                if out_coin and out_qty_raw:
                    price = verified_prices.get((out_coin, date_iso))
                    if price is not None and price > 0:
                        total = _quantize8(Decimal(str(out_qty_raw)) * price)
                if total is None and in_coin and in_qty_raw:
                    price = verified_prices.get((in_coin, date_iso))
                    if price is not None and price > 0:
                        total = _quantize8(Decimal(str(in_qty_raw)) * price)
            if total is not None and total > 0:
                event["auto_action"] = "import"
                event["auto_reason"] = None
                event["auto_total_value"] = _decimal_text(total)
                event["auto_valuation_method"] = "verified_price"
            else:
                _mark_pending(
                    event,
                    status=PENDING_CONVERT_VALUATION,
                    reason="convert_valuation_not_1to1",
                )
            continue
        if kind == "TOKEN_MIGRATION":
            _mark_pending(
                event,
                status=PENDING_TOKEN_MIGRATION,
                reason="token_migration_confirmation_required",
            )
            continue
        if kind == "ASSET_TRANSFER":
            row_index = event.get("row_index")
            row = rows_by_index.get(row_index) if row_index is not None else None
            verified_source: str | None = None
            signature: tuple[str, str, Decimal] | None = None
            if (
                row is not None
                and row.operation == "Thirdparty Wallet Transfer"
                and row.coin
                and row.change is not None
                and row.change > 0
                and row.executed_at is not None
            ):
                signature = (
                    row.executed_at.isoformat(timespec="seconds"),
                    row.coin.upper(),
                    row.change,
                )
                verified_source = VERIFIED_EXTERNAL_TRANSFERS.get(signature)
                if signature in seen_external_signatures:
                    event["auto_action"] = "already_imported"
                    event["auto_reason"] = None
                    event["overlap_status"] = "already_imported"
                    event["new_source_rows"] = []
                    event["external_transfer_matched_transaction_id"] = (
                        previous_external_transaction_ids.get(signature)
                    )
                    continue
            if verified_source is not None:
                event["auto_action"] = "import"
                event["auto_reason"] = None
                event["external_transfer_source"] = verified_source
                if signature is not None:
                    seen_external_signatures.add(signature)
            else:
                _mark_pending(
                    event,
                    status=PENDING_THIRDPARTY_TRANSFER,
                    reason="transfer_counterparty_decision_required",
                )
            continue
        _mark_pending(
            event,
            status=PENDING_REVIEW_STATUS,
            reason="unsupported_auto_policy",
        )

    # Fixed-point feasibility: keep verified imports only when the partial
    # ledger (pending rows excluded) can represent them without inventing
    # opening balances outside the approved coin policy.
    import_ids = {
        event["event_group_id"] for event in events if event.get("auto_action") == "import"
    }
    forced_pending: dict[str, tuple[str, str]] = {}

    while True:
        active = [
            event
            for event in events
            if event["event_group_id"] in import_ids
            and event["event_group_id"] not in forced_pending
        ]
        active.sort(key=_event_sort_key)
        effects_by_id: dict[str, dict[str, Decimal] | None] = {
            event["event_group_id"]: _event_effects(event, rows_by_index)
            for event in active
        }
        malformed = [
            event
            for event in active
            if effects_by_id.get(event["event_group_id"]) is None
        ]
        if malformed:
            for event in malformed:
                forced_pending[event["event_group_id"]] = (
                    PENDING_REVIEW_STATUS,
                    "inventory_due_pending_events",
                )
            continue

        holdings = existing_holdings or []
        balances: dict[str, Decimal] = defaultdict(Decimal)
        cost_known: dict[str, bool] = {
            str(coin).upper(): bool(flag)
            for coin, flag in (existing_cost_known or {}).items()
        }
        timeline_items: list[tuple[datetime, int, int, str, object]] = []
        for coin, holding_dt, holding_delta in holdings:
            timeline_items.append((holding_dt, 0, 0, coin, holding_delta))
        for event in active:
            event_dt_text = event.get("executed_at")
            if event_dt_text:
                try:
                    event_dt = datetime.fromisoformat(str(event_dt_text))
                except ValueError:
                    event_dt = datetime.min
            else:
                event_dt = datetime.min
            source_rows = event.get("source_rows") or []
            timeline_items.append(
                (
                    event_dt,
                    1,
                    min(source_rows) if source_rows else 0,
                    event["event_group_id"],
                    event,
                )
            )
        timeline_items.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
        failed_event: dict | None = None
        failed_override: tuple[str, str] | None = None
        for item in timeline_items:
            if item[1] == 0:
                balances[item[3]] += item[4]  # type: ignore[operator, index]
                continue
            event = item[4]
            assert isinstance(event, dict)
            effects = effects_by_id[event["event_group_id"]] or {}
            kind = event["kind"]
            if kind in {"BUY", "SELL"}:
                base_coin = (event.get("base_coin") or "").upper()
                settlement_coin = (event.get("settlement_coin") or "").upper()
                fee_coin = (event.get("fee_coin") or "").upper() or None
                fee_raw = event.get("fee_quantity")
                fee_qty = Decimal(str(fee_raw)) if fee_raw is not None else Decimal(0)
                if (
                    fee_coin
                    and fee_qty > 0
                    and fee_coin not in {base_coin, settlement_coin}
                    and (
                        balances[fee_coin] < fee_qty
                        or not cost_known.get(fee_coin, False)
                    )
                ):
                    failed_event = event
                    failed_override = (
                        PENDING_FEE_COST_BASIS,
                        "fee_asset_cost_basis_unknown",
                    )
                    break
            insufficient = any(
                delta < 0 and balances[coin] + delta < 0
                for coin, delta in effects.items()
            )
            if insufficient:
                failed_event = event
                break
            previous_balances = {coin: balances[coin] for coin in effects}
            for coin, delta in effects.items():
                balances[coin] += delta
                previous_qty = previous_balances[coin]
                new_qty = balances[coin]
                if delta > 0:
                    if kind == "BUY":
                        known_added = coin == base_coin
                    elif kind == "SELL":
                        known_added = coin == settlement_coin
                    elif kind == "REWARD":
                        known_added = True
                    elif kind == "SWAP":
                        out_coin = (event.get("out_coin") or "").upper()
                        known_added = cost_known.get(out_coin, False)
                    elif kind == "SMALL_ASSET_EXCHANGE":
                        known_added = coin == "BNB" and (
                            event.get("auto_total_value") is not None
                        )
                    elif kind == "ASSET_TRANSFER":
                        # Verified Binance TR external transfers keep unknown cost.
                        known_added = False
                    else:
                        known_added = True
                    if previous_qty == 0:
                        cost_known[coin] = known_added
                    else:
                        cost_known[coin] = cost_known.get(coin, False) and known_added
                elif new_qty == 0:
                    cost_known[coin] = True

        if failed_event is not None:
            if failed_override is not None:
                forced_pending[failed_event["event_group_id"]] = failed_override
            elif failed_event["kind"] == "SMALL_ASSET_EXCHANGE":
                forced_pending[failed_event["event_group_id"]] = (
                    PENDING_SMALL_ASSET_INVENTORY,
                    "source_inventory_due_pending_events",
                )
            else:
                forced_pending[failed_event["event_group_id"]] = (
                    PENDING_TRADE_INVENTORY,
                    "inventory_due_pending_events",
                )
            continue

        break

    for event_group_id, (status, reason) in forced_pending.items():
        event = next(e for e in events if e["event_group_id"] == event_group_id)
        _mark_pending(event, status=status, reason=reason)

    # Apply row statuses/ledger effects and clear resolved decision codes.
    for event in events:
        action = event.get("auto_action")
        kind = event["kind"]
        source_rows = [
            rows_by_index[index]
            for index in event.get("source_rows", [])
            if index in rows_by_index
        ]
        pending_indexes = set(_event_pending_rows(event)) if action == "pending" else set()
        if action in {"already_imported", "already_pending"}:
            event["status"] = action
            event["decision_codes"] = []
            for row in source_rows:
                row.status = "already_imported"
                row.overlap_status = "exact"
                row.decision_codes = []
            continue
        if action == "import":
            event["status"] = "classified"
            event["decision_codes"] = []
            for row in source_rows:
                row.status = "classified"
                row.decision_codes = []
            continue
        if action == "pending":
            if kind == "DUAL_INVESTMENT_PENDING":
                if event.get("overlap_status") == "partial":
                    event["status"] = PENDING_EVENT_OVERLAP
            elif event.get("pending_status") in {
                PENDING_REWARD_VALUATION,
                PENDING_CONVERT_VALUATION,
            }:
                event["status"] = "needs_valuation"
            else:
                event["status"] = PENDING_REVIEW_STATUS
            reason = event.get("auto_reason")
            for row in source_rows:
                if row.index not in pending_indexes:
                    row.status = "already_imported"
                    row.overlap_status = "exact"
                    row.decision_codes = []
                    continue
                row.status = event["status"]
                row.overlap_status = "new"
                row.ledger_effect = PENDING_REVIEW_LEDGER_EFFECT
                if (
                    reason
                    and not (
                        kind == "DUAL_INVESTMENT_PENDING"
                        and event.get("overlap_status") != "partial"
                    )
                    and reason not in row.decision_codes
                ):
                    row.decision_codes.append(reason)
            continue
        if action == "skip":
            event["status"] = "internal_no_ledger"

    opening_balances: list[dict] = []
    existing_opening = existing_opening_balance_coins or set()
    for coin in sorted(OPENING_BALANCE_POLICY_COINS):
        if coin not in initial_opening_required or coin in existing_opening:
            continue
        candidate_key = hashlib.sha256(
            f"opening|{coin}|{PENDING_OPENING_BALANCE}".encode()
        ).hexdigest()
        opening_balances.append(
            {
                "coin": coin,
                "quantity": None,
                "status": PENDING_OPENING_BALANCE,
                "action": "pending",
                "reason": "opening_quantity_uncertain_due_pending_events",
                "executed_at": None,
                "source_rows": [],
                "candidate_key": candidate_key,
                "pending_status": PENDING_OPENING_BALANCE,
            }
        )
    return opening_balances


def _pending_audit_event_entry(
    event: dict, rows_by_index: dict[int, ParsedBinanceRow]
) -> dict:
    pending_source = event.get("new_source_rows")
    if pending_source is None:
        pending_source = event.get("source_rows", [])
    source_rows = sorted(int(index) for index in pending_source)
    source_keys = "|".join(
        sorted(
            (rows_by_index[index].source_event_candidate_key or "")
            for index in source_rows
            if index in rows_by_index
        )
    )
    pending_status = str(
        event.get("pending_status") or event.get("status") or PENDING_REVIEW_STATUS
    )
    candidate_key = hashlib.sha256(
        f"{event['kind']}|{pending_status}|{source_keys}".encode()
    ).hexdigest()
    coins = sorted(
        {
            rows_by_index[index].coin
            for index in source_rows
            if index in rows_by_index and rows_by_index[index].coin
        }
    )
    first_row = rows_by_index.get(source_rows[0]) if source_rows else None
    coin = (
        event.get("reward_coin")
        or event.get("source_coin")
        or event.get("out_coin")
        or event.get("coin")
        or (coins[0] if len(coins) == 1 else None)
        or (first_row.coin if first_row else None)
    )
    quantity = (
        event.get("reward_quantity")
        or event.get("quantity")
        or event.get("source_quantity")
        or event.get("out_quantity")
        or event.get("principal_quantity")
        or event.get("settlement_quantity")
        or event.get("yield_quantity")
    )
    reason = event.get("auto_reason") or pending_status
    return {
        "candidate_key": candidate_key,
        "event_group_id": event["event_group_id"],
        "kind": event["kind"],
        "status": pending_status,
        "coin": coin,
        "principal_quantity": quantity,
        "settlement_quantity": event.get("settlement_quantity"),
        "yield_quantity": event.get("yield_quantity"),
        "source_rows": source_rows,
        "details": {
            "reason": reason,
            "message": _row_decision_message(str(reason)),
            "pending_status": pending_status,
            "executed_at": event.get("executed_at"),
            "coins": coins,
            "operation_count": len(source_rows),
        },
    }


def _plan_core(
    *,
    file_hash: str,
    rows: list[ParsedBinanceRow],
    events: list[dict],
    same_file_imported: bool,
    existing_instruments: dict[str, int],
    verified_prices: dict[tuple[str, str], Decimal],
    opening_balances: list[dict] | None = None,
) -> dict:
    used_verified = {
        f"{coin}|{date}": _decimal_text(price)
        for (coin, date), price in sorted(verified_prices.items())
        if price is not None
    }
    core = {
        "version": "binance-plan-v1",
        "file_hash": file_hash,
        "same_file_imported": same_file_imported,
        "existing_instruments": {
            str(symbol): int(instrument_id)
            for symbol, instrument_id in sorted(existing_instruments.items())
        },
        "rows": [
            {
                "index": row.index,
                "executed_at": row.executed_at.isoformat() if row.executed_at else None,
                "account": row.account,
                "operation": row.operation,
                "coin": row.coin,
                "change": _decimal_text(row.change),
                "classification": row.classification,
                "ledger_effect": row.ledger_effect,
                "status": row.status,
                "decision_codes": sorted(row.decision_codes),
                "overlap_status": row.overlap_status,
                "source_event_candidate_key": row.source_event_candidate_key,
                "event_group_id": row.event_group_id,
            }
            for row in rows
        ],
        "events": [
            {
                "event_group_id": event["event_group_id"],
                "kind": event["kind"],
                "status": event["status"],
                "executed_at": event.get("executed_at"),
                "source_rows": event.get("source_rows", []),
                "legs": event.get("legs", []),
                "decision_codes": sorted(event.get("decision_codes", [])),
                "overlap_status": event.get("overlap_status"),
                "total_value": event.get("total_value"),
                "valuation_method": event.get("valuation_method"),
                "valuation_status": event.get("valuation_status"),
                "valuation_required": event.get("valuation_required"),
                "verified_price": event.get("verified_price"),
                "source_coin": event.get("source_coin"),
                "source_quantity": event.get("source_quantity"),
                "bnb_quantity": event.get("bnb_quantity"),
                "pending_status": event.get("pending_status"),
                "pending_kind": event.get("pending_kind"),
                "candidate_key": event.get("candidate_key"),
                "principal_quantity": event.get("principal_quantity"),
                "settlement_quantity": event.get("settlement_quantity"),
                "yield_quantity": event.get("yield_quantity"),
                "raw_signed_net": event.get("raw_signed_net"),
                "overlap_matched_rows": event.get("overlap_matched_rows"),
                "auto_action": event.get("auto_action"),
                "auto_reason": event.get("auto_reason"),
                "auto_total_value": event.get("auto_total_value"),
                "auto_valuation_method": event.get("auto_valuation_method"),
                "external_transfer_source": event.get("external_transfer_source"),
            }
            for event in events
        ],
        "opening_balances": list(opening_balances or []),
        "verified_prices": used_verified,
    }
    return core


def build_binance_plan(
    parsed: ParsedBinanceFile,
    *,
    file_name: str | None = None,
    file_hash: str | None = None,
    context: dict | None = None,
) -> tuple[dict, dict]:
    """Build deterministic preview + plan; pure given parsed/context (no writes)."""
    context = context or {}
    verified_prices_raw = context.get("verified_prices") or {}
    verified_prices: dict[tuple[str, str], Decimal] = {}
    for key, value in verified_prices_raw.items():
        if isinstance(key, tuple) and len(key) == 2:
            coin, date_iso = str(key[0]).upper(), str(key[1])
        else:
            coin, date_iso = str(key).split("|", 1)
            coin = coin.upper()
        price = value if isinstance(value, Decimal) else Decimal(str(value))
        if price > 0:
            verified_prices[(coin, date_iso)] = price
    previous_keys = {str(value) for value in context.get("previous_candidate_keys", ())}
    previous_imported_transactions = {
        str(key): int(value)
        for key, value in (context.get("previous_imported_transactions") or {}).items()
    }
    previous_pending_source_keys = {
        str(value) for value in context.get("previous_pending_source_keys", ())
    }
    previous_pending_candidate_keys = {
        str(value) for value in context.get("previous_pending_candidate_keys", ())
    }
    previous_pending_groups = {
        str(group_id): frozenset(str(value) for value in values)
        for group_id, values in (
            context.get("previous_pending_groups") or {}
        ).items()
    }
    previous_external_transfer_signatures: set[tuple[str, str, Decimal]] = set()
    previous_external_transfer_transactions: dict[tuple[str, str, Decimal], int] = {}
    for item in context.get("previous_external_transfer_signatures") or ():
        try:
            executed_iso, coin, quantity_text = item
            previous_external_transfer_signatures.add(
                (str(executed_iso), str(coin).upper(), Decimal(str(quantity_text)))
            )
        except (TypeError, ValueError, InvalidOperation):
            continue
    for item in context.get("previous_external_transfer_transactions") or ():
        try:
            executed_iso, coin, quantity_text, transaction_id = item
            signature = (
                str(executed_iso),
                str(coin).upper(),
                Decimal(str(quantity_text)),
            )
            previous_external_transfer_signatures.add(signature)
            previous_external_transfer_transactions[signature] = int(transaction_id)
        except (TypeError, ValueError, InvalidOperation):
            continue
    same_file_imported = bool(context.get("same_file_imported"))
    existing_instruments = {
        str(symbol).upper(): int(instrument_id)
        for symbol, instrument_id in (context.get("existing_instruments") or {}).items()
    }
    existing_holdings: list[tuple[str, datetime, Decimal]] = []
    for item in context.get("existing_holdings") or ():
        try:
            coin, executed_iso, delta_text = item
            existing_holdings.append(
                (
                    str(coin).upper(),
                    datetime.fromisoformat(str(executed_iso)),
                    Decimal(str(delta_text)),
                )
            )
        except (TypeError, ValueError, InvalidOperation):
            continue
    existing_cost_known = {
        str(coin).upper(): bool(flag)
        for coin, flag in (context.get("existing_cost_known") or {}).items()
    }
    existing_opening_balance_coins = {
        str(coin).upper()
        for coin in (context.get("existing_opening_balance_coins") or ())
    }
    effective_file_hash = file_hash or parsed.file_hash or ""

    # Work on a defensive copy: plan construction mutates row status/flags in
    # place, but the caller's ParsedBinanceFile must stay reusable/idempotent.
    rows = [
        replace(
            row,
            decision_codes=list(row.decision_codes),
            warnings=list(row.warnings),
            errors=list(row.errors),
        )
        for row in parsed.rows
    ]
    rows_by_index = {row.index: row for row in rows}
    _mark_within_file_duplicate_candidates(rows)
    trade_events = _build_trade_events(rows)
    small_asset_events, small_asset_pairing_notes = _build_small_asset_events(rows)
    swap_events, swap_pairing_notes = _build_swap_events(rows)
    migration_events, migration_pairing_notes = _build_migration_events(rows)
    dual_pending_events, pending_items = _build_dual_investment_events(rows)
    other_events = _build_transfer_and_internal_events(rows)
    reward_events = _build_reward_events(rows)
    events = [
        *trade_events,
        *small_asset_events,
        *swap_events,
        *migration_events,
        *dual_pending_events,
        *other_events,
        *reward_events,
    ]
    _annotate_stage3(
        rows,
        events,
        verified_prices=verified_prices,
        previous_keys=previous_keys,
        previous_pending_source_keys=previous_pending_source_keys,
        previous_pending_candidate_keys=previous_pending_candidate_keys,
        previous_pending_groups=previous_pending_groups,
    )
    initial_opening_required = {
        item["coin"]
        for item in _build_coin_reconciliation(rows)
        if item["ledger_opening_balance_required"]
    }
    events.sort(
        key=lambda event: (
            event.get("executed_at") or "",
            event["event_group_id"],
        )
    )
    opening_balances = _apply_auto_policy(
        rows,
        events,
        verified_prices=verified_prices,
        initial_opening_required=initial_opening_required,
        existing_holdings=existing_holdings,
        existing_cost_known=existing_cost_known,
        existing_opening_balance_coins=existing_opening_balance_coins,
        previous_external_transfer_signatures=previous_external_transfer_signatures,
        previous_external_transfer_transactions=previous_external_transfer_transactions,
    )
    normalized_opening_balances: list[dict] = []
    for opening in opening_balances:
        if opening.get("candidate_key") in previous_pending_candidate_keys:
            already_pending_opening = dict(opening)
            already_pending_opening["action"] = "already_pending"
            already_pending_opening["overlap_status"] = "already_pending"
            normalized_opening_balances.append(already_pending_opening)
        else:
            normalized_opening_balances.append(opening)
    opening_balances = normalized_opening_balances
    pairing_notes = [
        *small_asset_pairing_notes,
        *swap_pairing_notes,
        *migration_pairing_notes,
    ]
    for event in [*trade_events, *other_events]:
        if len(event.get("source_rows", [])) > 1 and event["kind"] in {"BUY", "SELL"}:
            pairing_notes.append(
                {
                    "event_group_id": event["event_group_id"],
                    "kind": event["kind"],
                    "method": event["pairing"]["method"],
                    "ambiguous": bool(event["pairing"]["ambiguous"]),
                    "source_rows": event["source_rows"],
                    "note": "Aynı timestamp trade grubu "
                    + (
                        "belirsiz."
                        if event["pairing"]["ambiguous"]
                        else "fiyat/tutar tutarlılığıyla eşleşti."
                    ),
                }
            )
    pairing_notes.sort(key=lambda item: item["source_rows"][0] if item["source_rows"] else 0)

    classification_counts = Counter(row.classification for row in rows)
    status_counts = Counter(row.status for row in rows)
    operation_groups: dict[str, list[ParsedBinanceRow]] = defaultdict(list)
    for row in rows:
        operation_groups[row.operation or "(eksik)"].append(row)
    operation_counts = []
    for operation, group in sorted(
        operation_groups.items(), key=lambda item: (-len(item[1]), item[0])
    ):
        operation_counts.append(
            {
                "operation": operation,
                "count": len(group),
                "classification": sorted({r.classification for r in group}),
                "status_counts": dict(sorted(Counter(r.status for r in group).items())),
                "decision_required_count": sum(1 for r in group if r.requires_user_decision),
                "coin_count": len({r.coin for r in group if r.coin}),
            }
        )

    coin_reconciliation = _build_coin_reconciliation(rows)
    decision_items = _build_decision_items(rows, events)

    valuation_requirements: list[dict] = []
    reward_category_counts: Counter[str] = Counter()
    reward_valuation_groups: dict[tuple[str, str, str], dict] = {}
    for event in events:
        if event["kind"] == "REWARD" and event.get("overlap_status") != "already_imported":
            category = event.get("reward_category") or "reward"
            reward_category_counts[category] += 1
            if event.get("valuation_required"):
                row = rows_by_index[event["row_index"]]
                date_iso = _parse_iso_date(event.get("executed_at")) or ""
                item = {
                    "event_group_id": event["event_group_id"],
                    "source_rows": event["source_rows"],
                    "kind": "REWARD",
                    "coin": row.coin,
                    "date": date_iso,
                    "quantity": _decimal_text(abs(row.change)) if row.change else None,
                    "operation": row.operation,
                    "reward_category": category,
                    "message": _row_decision_message("reward_valuation_required"),
                }
                valuation_requirements.append(item)
                group_key = (row.coin or "", date_iso, category)
                group = reward_valuation_groups.setdefault(
                    group_key,
                    {
                        "coin": row.coin,
                        "date": date_iso,
                        "reward_category": category,
                        "operations": set(),
                        "source_indexes": [],
                        "count": 0,
                        "total_quantity": Decimal(0),
                    },
                )
                group["operations"].add(row.operation or "")
                group["source_indexes"].append(row.index)
                group["count"] += 1
                if row.change is not None:
                    group["total_quantity"] += abs(row.change)
    reward_groups = []
    for key in sorted(reward_valuation_groups):
        group = reward_valuation_groups[key]
        reward_groups.append(
            {
                "coin": group["coin"],
                "date": group["date"],
                "reward_category": group["reward_category"],
                "operations": sorted(group["operations"]),
                "source_indexes": sorted(group["source_indexes"]),
                "count": group["count"],
                "total_quantity": _decimal_text(group["total_quantity"]) or "0",
            }
        )
    for event in events:
        if (
            event["kind"] == "SWAP"
            and "convert_valuation_not_1to1" in event.get("decision_codes", [])
            and event.get("overlap_status") != "already_imported"
        ):
            valuation_requirements.append(
                {
                    "event_group_id": event["event_group_id"],
                    "source_rows": event["source_rows"],
                    "kind": "SWAP",
                    "coin": event.get("out_coin"),
                    "date": _parse_iso_date(event.get("executed_at")),
                    "quantity": event.get("out_quantity"),
                    "operation": "Binance Convert",
                    "reward_category": None,
                    "message": _row_decision_message("convert_valuation_not_1to1"),
                }
            )

    reward_valuation_required_count = sum(
        1 for item in valuation_requirements if item["kind"] == "REWARD"
    )
    convert_valuation_required_count = sum(
        1 for item in valuation_requirements if item["kind"] == "SWAP"
    )
    def _pending_rows_for(event: dict) -> list[int]:
        new_rows = event.get("new_source_rows")
        if new_rows is not None:
            return [int(index) for index in new_rows]
        return [int(index) for index in event.get("source_rows", [])]

    pending_events = [e for e in events if e["kind"] == "DUAL_INVESTMENT_PENDING"]
    events_by_id_for_pending = {e["event_group_id"]: e for e in pending_events}
    filtered_pending_items: list[dict] = []
    for item in pending_items:
        event = events_by_id_for_pending.get(item["event_group_id"])
        if event is None or event.get("auto_action") != "pending":
            continue
        event_pending_status = str(
            event.get("pending_status") or item.get("pending_status") or ""
        )
        if item.get("pending_status") != event_pending_status:
            item = dict(item)
            item["pending_status"] = event_pending_status
        pending_rows = sorted(_pending_rows_for(event))
        if pending_rows != sorted(item["source_rows"]):
            if item.get("source_rows") is not None:
                item = dict(item)
            item["source_rows"] = pending_rows
            source_keys = "|".join(
                sorted(
                    rows_by_index[index].source_event_candidate_key or ""
                    for index in pending_rows
                    if index in rows_by_index
                )
            )
            coin = str(event.get("coin") or item.get("coin") or "")
            item["candidate_key"] = hashlib.sha256(
                f"{item['pending_kind']}|{coin}|{source_keys}".encode()
            ).hexdigest()
        item["overlap_status"] = event.get("overlap_status", "new")
        item["overlap_matched_rows"] = event.get("overlap_matched_rows", [])
        filtered_pending_items.append(item)
    pending_items = filtered_pending_items
    pending_items.sort(
        key=lambda item: (
            item["source_rows"][0] if item["source_rows"] else 0,
            item["candidate_key"],
        )
    )
    pending_action_events = [
        event for event in events if event.get("auto_action") == "pending"
    ]
    already_pending_events_represented = [
        event for event in events if event.get("auto_action") == "already_pending"
    ]
    opening_new_pending = [
        opening for opening in opening_balances if opening.get("action") == "pending"
    ]
    opening_already_pending = [
        opening for opening in opening_balances if opening.get("action") == "already_pending"
    ]
    opening_pending_represented = [*opening_new_pending, *opening_already_pending]

    new_pending_source_rows = sum(
        len(_pending_rows_for(event)) for event in pending_action_events
    )
    partial_new_pending_source_rows = sum(
        len(_pending_rows_for(event))
        for event in pending_action_events
        if event.get("overlap_status") == "partial"
    )
    already_pending_source_rows = sum(
        1 for row in rows if row.previous_overlap_kind == "pending"
    )
    total_pending_source_rows = new_pending_source_rows + already_pending_source_rows
    total_pending_events = (
        len(pending_action_events)
        + len(already_pending_events_represented)
        + len(opening_pending_represented)
    )
    new_pending_event_count = len(pending_action_events) + len(opening_new_pending)
    already_pending_event_count = (
        len(already_pending_events_represented) + len(opening_already_pending)
    )

    di_events_represented = [
        event
        for event in pending_events
        if event.get("auto_action") in {"pending", "already_pending"}
    ]
    di_candidate_events_represented = [
        event
        for event in di_events_represented
        if event.get("pending_kind") == "candidate_cycle"
    ]
    di_unresolved_events_represented = [
        event
        for event in di_events_represented
        if event.get("pending_kind") != "candidate_cycle"
    ]
    di_ds_pending_rows = sum(
        len(event.get("source_rows", [])) for event in di_events_represented
    )
    di_ds_candidate_rows = sum(
        len(event.get("source_rows", [])) for event in di_candidate_events_represented
    )
    di_ds_unresolved_rows = sum(
        len(event.get("source_rows", [])) for event in di_unresolved_events_represented
    )

    candidate_pending_events = [
        e
        for e in pending_action_events
        if e["kind"] == "DUAL_INVESTMENT_PENDING"
        and e.get("pending_status") == PENDING_CANDIDATE_STATUS
    ]
    unresolved_pending_events = [
        e
        for e in pending_action_events
        if e["kind"] == "DUAL_INVESTMENT_PENDING"
        and e.get("pending_status") == PENDING_UNRESOLVED_STATUS
    ]
    # Legacy fields keep their historical new-DI/DS-only meaning.
    pending_row_count = sum(1 for row in rows if row.status in _PENDING_STATUSES)
    candidate_pending_rows = sum(len(_pending_rows_for(e)) for e in candidate_pending_events)
    unresolved_pending_rows = sum(len(_pending_rows_for(e)) for e in unresolved_pending_events)
    pending_summary = {
        "pending_rows": pending_row_count,
        "di_ds_pending_rows": di_ds_pending_rows,
        "di_ds_candidate_rows": di_ds_candidate_rows,
        "di_ds_unresolved_rows": di_ds_unresolved_rows,
        "di_ds_candidate_events": len(di_candidate_events_represented),
        "di_ds_unresolved_events": len(di_unresolved_events_represented),
        "total_pending_source_rows": total_pending_source_rows,
        "new_pending_source_rows": new_pending_source_rows,
        "partial_new_pending_source_rows": partial_new_pending_source_rows,
        "already_pending_source_rows": already_pending_source_rows,
        "total_pending_events": total_pending_events,
        "new_pending_event_count": new_pending_event_count,
        "already_pending_event_count": already_pending_event_count,
        "candidate_pending_rows": candidate_pending_rows,
        "unresolved_pending_rows": unresolved_pending_rows,
        "candidate_pending_events": len(candidate_pending_events),
        "unresolved_pending_events": len(unresolved_pending_events),
        "already_pending_events": sum(
            1 for e in pending_events if e.get("overlap_status") == "already_pending"
        ),
        "partial_pending_events": sum(
            1 for e in pending_events if e.get("overlap_status") == "partial"
        ),
        "new_pending_events": sum(
            1 for e in pending_events if e.get("overlap_status") == "new"
        ),
        "candidate_status": PENDING_CANDIDATE_STATUS,
        "unresolved_status": PENDING_UNRESOLVED_STATUS,
        "ledger_effect": PENDING_REVIEW_LEDGER_EFFECT,
    }
    candidate_matches = [
        {
            "candidate_key": item["candidate_key"],
            "event_group_id": item["event_group_id"],
            "kind": item["kind"],
            "status": item["pending_status"],
            "coin": item.get("coin"),
            "principal_quantity": item.get("principal_quantity"),
            "settlement_quantity": item.get("settlement_quantity"),
            "yield_quantity": item.get("yield_quantity"),
            "source_rows": list(item["source_rows"]),
            "details": {
                "account": item.get("account"),
                "operation": "Dual Investment / Dual Savings",
                "raw_signed_net": item.get("raw_signed_net"),
                "amount_invariant_checked": item.get("amount_invariant_checked"),
                "amount_invariant_matches": item.get("amount_invariant_matches"),
                "overlap_status": item.get("overlap_status"),
                "note": item.get("note"),
            },
        }
        for item in pending_items
    ]
    auto_pending_events = [
        event
        for event in pending_action_events
        if event["kind"] != "DUAL_INVESTMENT_PENDING"
    ]
    auto_import_events = [
        event for event in events if event.get("auto_action") == "import"
    ]
    for event in auto_pending_events:
        candidate_matches.append(_pending_audit_event_entry(event, rows_by_index))
    for opening in opening_balances:
        if opening.get("action") != "pending":
            continue
        candidate_matches.append(
            {
                "candidate_key": opening["candidate_key"],
                "event_group_id": f"opening-{opening['coin']}",
                "kind": "OPENING_BALANCE",
                "status": PENDING_OPENING_BALANCE,
                "coin": opening["coin"],
                "principal_quantity": None,
                "settlement_quantity": None,
                "yield_quantity": None,
                "source_rows": [],
                "details": {
                    "reason": opening.get("reason"),
                    "message": _row_decision_message(str(opening.get("reason"))),
                    "pending_status": PENDING_OPENING_BALANCE,
                },
            }
        )
    auto_pending_rows_count = sum(
        len(_pending_rows_for(event)) for event in pending_action_events
    )
    auto_pending_summary = {
        "pending_events": len(pending_action_events),
        "pending_rows": auto_pending_rows_count,
        "planned_import_events": len(auto_import_events),
        "planned_import_rows": sum(
            len(event.get("source_rows", [])) for event in auto_import_events
        ),
        "opening_balance_planned": sum(
            1 for item in opening_balances if item.get("action") == "import"
        ),
        "opening_balance_pending": sum(
            1 for item in opening_balances if item.get("action") == "pending"
        ),
        "opening_balance_already_pending": len(opening_already_pending),
        "opening_balance_total_pending": len(opening_pending_represented),
        "total_pending_source_rows": total_pending_source_rows,
        "new_pending_source_rows": new_pending_source_rows,
        "partial_new_pending_source_rows": partial_new_pending_source_rows,
        "already_pending_source_rows": already_pending_source_rows,
        "total_pending_events": total_pending_events,
        "by_status": dict(
            sorted(
                Counter(
                    str(event.get("pending_status") or event.get("status"))
                    for event in pending_action_events
                ).items()
            )
        ),
        "by_reason": dict(
            sorted(
                Counter(
                    str(event.get("auto_reason") or "unknown")
                    for event in pending_action_events
                ).items()
            )
        ),
        "by_kind": dict(
            sorted(Counter(event["kind"] for event in pending_action_events).items())
        ),
        "planned_import_by_kind": dict(
            sorted(Counter(event["kind"] for event in auto_import_events).items())
        ),
    }
    plan_core = _plan_core(
        file_hash=effective_file_hash,
        rows=rows,
        events=events,
        same_file_imported=same_file_imported,
        existing_instruments=existing_instruments,
        verified_prices=verified_prices,
        opening_balances=opening_balances,
    )
    plan_hash = hashlib.sha256(
        json.dumps(plan_core, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
            "utf-8"
        )
    ).hexdigest()

    raw_negative = [
        item["coin"] for item in coin_reconciliation if item["raw_net_direction"] == "negative"
    ]
    raw_zero = [item["coin"] for item in coin_reconciliation if item["raw_net_direction"] == "zero"]
    raw_positive = [
        item["coin"] for item in coin_reconciliation if item["raw_net_direction"] == "positive"
    ]
    opening_required = [
        item["coin"] for item in coin_reconciliation if item["opening_balance_required"]
    ]
    timezone_hint = _timezone_hint_from_file_name(file_name)
    file_warnings: list[str] = list(parsed.file_warnings)
    file_warnings.append(
        "Timezone: kaynak duvar saati korunuyor; dosya adındaki saat dilimi bilgisi yalnız "
        "bilgi amaçlı gösteriliyor, UTC dönüşümü uygulanmıyor."
    )
    file_warnings.append(
        "Binance CSV'de benzersiz işlem kimliği yoktur. Dosya hash'i aynıysa kesin duplicate; "
        "Ref hash'i güvenilir olabilir; diğer eşleşmeler yalnız duplicate adayıdır ve "
        "otomatik silinmez/birleştirilmez."
    )
    file_warnings.append(
        "Aynı broker + dosya hash'i tekrar içe aktarmayı engeller; farklı dosyalarda "
        "source_event_candidate_key eşleşmeleri güvenli audit ile yönetilir."
    )
    reconciliation_warnings = [
        f"Ham CSV net dağılımı: {len(raw_negative)} net-negatif coin, "
        f"{len(raw_zero)} net-sıfır coin, {len(raw_positive)} net-pozitif coin.",
        f"Açılış bakiyesi gerektiren coin sayısı: {len(opening_required)} "
        f"({', '.join(opening_required) if opening_required else 'yok'}).",
        "Simple Earn subscription/redemption, staking purchase/redemption ve Spot↔Funding "
        "satırları toplam portföy iç hareketi olarak ledger dışı bırakıldı; gelir/gider "
        "sayılmadı.",
        "Belirsiz Convert, token migration, Thirdparty Wallet Transfer ve eksik değerli "
        "ödüller kullanıcıya sorulmadan pending audit'te tutulur; güvenli işlemler aktarılır.",
        f"DI/Dual Savings satırları ({di_ds_pending_rows}) pending audit olarak tutuluyor: "
        f"{len(di_candidate_events_represented)} aday çevrim ({PENDING_CANDIDATE_STATUS}), "
        f"{len(di_unresolved_events_represented)} belirsiz grup ({PENDING_UNRESOLVED_STATUS}); "
        "principal transferi, yield geliri veya opening balance üretilmedi.",
        "Small Assets Exchange ayrı SMALL_ASSET_EXCHANGE türüdür; token migration veya "
        "sıradan SWAP olarak etiketlenmez.",
    ]

    error_count = status_counts.get("error", 0)
    unsupported_count = status_counts.get("unsupported", 0)
    exact_overlap_rows = sum(1 for row in rows if row.overlap_status == "exact")
    already_imported_source_rows = sum(
        1 for row in rows if row.previous_overlap_kind == "imported"
    )
    already_imported_events = sum(
        1 for event in events if event.get("overlap_status") == "already_imported"
    )
    partial_overlap_events = sum(
        1 for event in events if event.get("overlap_status") == "partial"
    )
    commit_blocked_reasons: list[str] = []
    if same_file_imported:
        commit_blocked_reasons.append(_row_decision_message("file_already_imported"))
    if error_count or unsupported_count:
        commit_blocked_reasons.append(
            f"Dosyada {error_count} hata ve {unsupported_count} desteklenmeyen satır var; "
            "düzeltilmeden içe aktarılamaz."
        )
    # Pending/ambiguous rows are preserved as pending audit and never block the
    # verified partial import; only file-hash duplicate and parse errors block.

    matched_imported_transaction_ids = {
        previous_imported_transactions[row.source_event_candidate_key]
        for row in rows
        if row.source_event_candidate_key in previous_imported_transactions
        and row.overlap_status == "exact"
    }
    for event in events:
        matched_id = event.get("external_transfer_matched_transaction_id")
        if matched_id is not None:
            matched_imported_transaction_ids.add(int(matched_id))
    overlap_summary = {
        "same_file_imported": same_file_imported,
        "previous_candidate_keys": len(previous_keys),
        "exact_overlap_rows": exact_overlap_rows,
        "already_imported_source_rows": already_imported_source_rows,
        "already_pending_source_rows": already_pending_source_rows,
        "already_imported_transactions": len(matched_imported_transaction_ids),
        "already_imported_events": already_imported_events,
        "partial_overlap_events": partial_overlap_events,
    }
    binance_summary = {
        "total_rows": len(rows),
        "blank_rows": parsed.blank_rows,
        "operation_count": len(operation_groups),
        "coin_count": len(coin_reconciliation),
        "classified": status_counts.get("classified", 0),
        "needs_user_decision": status_counts.get("needs_user_decision", 0),
        "needs_valuation": status_counts.get("needs_valuation", 0),
        "internal_no_ledger": status_counts.get("internal_no_ledger", 0),
        "unsupported": unsupported_count,
        "error": error_count,
        "strong_ref_rows": sum(1 for row in rows if row.identity_strength == "strong_ref_hash"),
        "duplicate_candidate_rows": sum(1 for row in rows if row.duplicate_kind),
        "event_count": len(events),
        "swap_events": event_count(events, "SWAP"),
        "decision_item_count": len(decision_items),
        "raw_net_negative_coins": len(raw_negative),
        "raw_net_zero_coins": len(raw_zero),
        "raw_net_positive_coins": len(raw_positive),
        "opening_balance_required_coins": len(opening_required),
        "classified_events": sum(1 for e in events if e["status"] == "classified"),
        "reward_events": event_count(events, "REWARD"),
        "reward_valuation_required": reward_valuation_required_count,
        "convert_valuation_required": convert_valuation_required_count,
        "small_asset_exchange_events": event_count(events, "SMALL_ASSET_EXCHANGE"),
        "small_asset_unknown_value": sum(
            1
            for event in events
            if event["kind"] == "SMALL_ASSET_EXCHANGE"
            and event.get("valuation_status") == "unknown"
        ),
        "already_imported_source_rows": already_imported_source_rows,
        "already_imported_transactions": len(matched_imported_transaction_ids),
        "partial_overlap_events": partial_overlap_events,
        "pending_rows": pending_row_count,
        "di_ds_pending_rows": di_ds_pending_rows,
        "di_ds_candidate_rows": di_ds_candidate_rows,
        "di_ds_unresolved_rows": di_ds_unresolved_rows,
        "di_ds_candidate_events": len(di_candidate_events_represented),
        "di_ds_unresolved_events": len(di_unresolved_events_represented),
        "total_pending_source_rows": total_pending_source_rows,
        "new_pending_source_rows": new_pending_source_rows,
        "partial_new_pending_source_rows": partial_new_pending_source_rows,
        "already_pending_source_rows": already_pending_source_rows,
        "total_pending_events": total_pending_events,
        "new_pending_event_count": new_pending_event_count,
        "already_pending_event_count": already_pending_event_count,
        "candidate_pending_rows": candidate_pending_rows,
        "unresolved_pending_rows": unresolved_pending_rows,
        "candidate_pending_events": len(candidate_pending_events),
        "unresolved_pending_events": len(unresolved_pending_events),
        "pending_candidate_status": PENDING_CANDIDATE_STATUS,
        "pending_unresolved_status": PENDING_UNRESOLVED_STATUS,
        "auto_pending_events": auto_pending_summary["pending_events"],
        "auto_pending_rows": auto_pending_summary["pending_rows"],
        "auto_pending_by_status": auto_pending_summary["by_status"],
        "auto_pending_by_reason": auto_pending_summary["by_reason"],
        "auto_pending_by_kind": auto_pending_summary["by_kind"],
        "planned_import_events": auto_pending_summary["planned_import_events"],
        "planned_import_rows": auto_pending_summary["planned_import_rows"],
        "opening_balance_planned": auto_pending_summary["opening_balance_planned"],
        "opening_balance_pending": auto_pending_summary["opening_balance_pending"],
        "same_file_imported": same_file_imported,
        "plan_hash": plan_hash,
    }
    summary = {
        "total": len(rows),
        "buy": classification_counts.get("BUY", 0),
        "sell": classification_counts.get("SELL", 0),
        "swap": classification_counts.get("SWAP", 0),
        "swap_events": event_count(events, "SWAP"),
        "small_asset_exchange": classification_counts.get("SMALL_ASSET_EXCHANGE", 0),
        "small_asset_exchange_events": event_count(events, "SMALL_ASSET_EXCHANGE"),
        "reward": classification_counts.get("REWARD", 0),
        "reward_events": event_count(events, "REWARD"),
        "reward_valuation_required": reward_valuation_required_count,
        "convert_valuation_required": convert_valuation_required_count,
        "trade_leg": sum(
            classification_counts.get(key, 0)
            for key in ("TRADE_SPEND", "TRADE_REVENUE", "TRADE_FEE")
        ),
        "asset_transfer_in": classification_counts.get("ASSET_TRANSFER_IN", 0),
        "asset_transfer_out": classification_counts.get("ASSET_TRANSFER_OUT", 0),
        "internal_no_ledger": status_counts.get("internal_no_ledger", 0),
        "token_migration": sum(
            classification_counts.get(key, 0)
            for key in ("TOKEN_MIGRATION_IN", "TOKEN_MIGRATION_OUT")
        ),
        "needs_user_decision": status_counts.get("needs_user_decision", 0),
        "needs_valuation": status_counts.get("needs_valuation", 0),
        "classified": status_counts.get("classified", 0),
        "error": error_count,
        "unsupported": unsupported_count,
        "duplicate_possible": binance_summary["duplicate_candidate_rows"],
        "already_imported_source_rows": already_imported_source_rows,
        "already_imported_transactions": len(matched_imported_transaction_ids),
        "partial_overlap_events": partial_overlap_events,
        "pending_rows": pending_row_count,
        "di_ds_pending_rows": di_ds_pending_rows,
        "di_ds_candidate_rows": di_ds_candidate_rows,
        "di_ds_unresolved_rows": di_ds_unresolved_rows,
        "di_ds_candidate_events": len(di_candidate_events_represented),
        "di_ds_unresolved_events": len(di_unresolved_events_represented),
        "total_pending_source_rows": total_pending_source_rows,
        "new_pending_source_rows": new_pending_source_rows,
        "partial_new_pending_source_rows": partial_new_pending_source_rows,
        "already_pending_source_rows": already_pending_source_rows,
        "total_pending_events": total_pending_events,
        "new_pending_event_count": new_pending_event_count,
        "already_pending_event_count": already_pending_event_count,
        "candidate_pending_events": len(candidate_pending_events),
        "unresolved_pending_events": len(unresolved_pending_events),
        "auto_pending_events": auto_pending_summary["pending_events"],
        "auto_pending_rows": auto_pending_summary["pending_rows"],
        "planned_import_events": auto_pending_summary["planned_import_events"],
        "planned_import_rows": auto_pending_summary["planned_import_rows"],
        "opening_balance_planned": auto_pending_summary["opening_balance_planned"],
        "opening_balance_pending": auto_pending_summary["opening_balance_pending"],
    }

    legacy_rows = [_row_to_preview(row) for row in rows]
    binance_preview = {
        "broker": "Binance",
        "format_type": BINANCE_FORMAT_TYPE,
        "encoding": parsed.encoding,
        "delimiter": parsed.delimiter,
        "header": [column for column in parsed.header if column != "User ID"],
        "source_timezone_hint": timezone_hint,
        "timezone_applied": False,
        "timezone_confirmation_required": False,
        "timezone_note": (
            "Kaynak CSV duvar saati korunur; dosya adındaki saat dilimi bilgisi yalnız "
            "bilgi amaçlıdır ve UTC dönüşümü uygulanmaz."
        ),
        "stage1_read_only": False,
        "commit_enabled": True,
        "plan_version": "binance-plan-v1",
        "plan_hash": plan_hash,
        "account_currency": "USD",
        "commit_blocked_reasons": commit_blocked_reasons,
        "overlap": overlap_summary,
        "pending_summary": pending_summary,
        "pending_items": pending_items,
        "auto_pending_summary": auto_pending_summary,
        "opening_balances": opening_balances,
        "reward_summary": {
            "total_events": event_count(events, "REWARD"),
            "by_category": dict(sorted(reward_category_counts.items())),
            "valuation_required": reward_valuation_required_count,
            "verified_price_events": sum(
                1
                for event in events
                if event["kind"] == "REWARD"
                and event.get("valuation_status") == "verified_price"
            ),
        },
        "reward_valuation_groups": reward_groups,
        "valuation_requirements": valuation_requirements,
        "summary": binance_summary,
        "classification_counts": dict(sorted(classification_counts.items())),
        "status_counts": dict(sorted(status_counts.items())),
        "operation_counts": operation_counts,
        "coin_reconciliation": coin_reconciliation,
        "events": events,
        "decision_items": decision_items,
        "pairing_notes": pairing_notes,
        "duplicate_policy": [
            (
                "Aynı broker + dosya hash'i kesin duplicate sinyalidir ve yeniden "
                "içe aktarmayı engeller."
            ),
            (
                "Farklı dosyalarda kaynak satır aday anahtarı (içerik + tekrar sıra numarası) "
                "önceki BINANCE batch audit satırlarıyla karşılaştırılır."
            ),
            (
                "Tam çakışan satırlar already_imported olarak audit edilir; meşru tekrarlar "
                "sıra numarasıyla korunur."
            ),
            (
                "Kısmi/çelişkili olay çakışması otomatik silinmez/birleştirilmez; pending "
                "audit'e alınır ve ham kullanıcı kimliği/cüzdan referansı/remark audit'e "
                "yazılmaz."
            ),
        ],
    }
    preview = {
        "broker": "Binance",
        "format_type": BINANCE_FORMAT_TYPE,
        "base_currency": "USD",
        "plan_hash": plan_hash,
        "commit_blocked_reasons": commit_blocked_reasons,
        "summary": summary,
        "currencies": ["USD"],
        "rows": legacy_rows,
        "estimated_positions": [],
        "estimated_cash_by_currency": {},
        "cash_ending_by_currency": {},
        "open_positions": [],
        "instrument_info": [],
        "reconciliation_warnings": reconciliation_warnings,
        "file_warnings": file_warnings,
        "binance": binance_preview,
    }
    plan = {
        "plan_hash": plan_hash,
        "plan_core": plan_core,
        "file_hash": effective_file_hash,
        "rows": rows,
        "rows_by_index": {row.index: row for row in rows},
        "events": events,
        "pending_items": pending_items,
        "pending_summary": pending_summary,
        "candidate_matches": candidate_matches,
        "decision_items": decision_items,
        "valuation_requirements": valuation_requirements,
        "opening_balances": opening_balances,
        "auto_pending_summary": auto_pending_summary,
        "overlap": overlap_summary,
        "same_file_imported": same_file_imported,
        "existing_instruments": existing_instruments,
        "verified_prices": verified_prices,
        "commit_blocked_reasons": commit_blocked_reasons,
    }
    return preview, plan


def build_binance_preview(
    parsed: ParsedBinanceFile,
    *,
    file_name: str | None = None,
    file_hash: str | None = None,
    context: dict | None = None,
) -> dict:
    """Build a preview dict without DB writes or provider calls."""
    preview, _plan = build_binance_plan(
        parsed,
        file_name=file_name,
        file_hash=file_hash,
        context=context,
    )
    return preview


def row_audit_fields(row: ParsedBinanceRow) -> dict:
    """Privacy-safe audit fields; raw remark/user/wallet references never enter."""
    if row.source_ref_hash or (
        row.remark_safe is not None and row.remark_safe in _SAFE_REMARK_LABELS
    ):
        remark_masked = row.remark_safe
    elif row.remark_safe:
        remark_masked = _MASKED_REMARK_LABEL
    else:
        remark_masked = None
    return {
        "source_index": row.index,
        "source_line": row.file_line,
        "source_account": row.account,
        "operation": row.operation,
        "coin": row.coin,
        "change_text": _decimal_text(row.change),
        "remark_masked": remark_masked,
        "source_ref_hash": row.source_ref_hash,
        "identity_strength": row.identity_strength,
        "classification": row.classification,
        "ledger_effect": row.ledger_effect,
        "status": row.status,
        "decision_codes": list(row.decision_codes),
        "warnings": list(row.warnings),
        "errors": list(row.errors),
        "operation_known": row.operation_known,
        "source_event_candidate_key": row.source_event_candidate_key,
        "event_group_id": row.event_group_id,
        "duplicate_kind": row.duplicate_kind,
    }


def event_count(events: list[dict], kind: str) -> int:
    return sum(1 for event in events if event["kind"] == kind)


def _build_decision_items(rows: list[ParsedBinanceRow], events: list[dict]) -> list[dict]:
    items: list[dict] = []
    seen_event_groups: set[str] = set()
    rows_by_index = {row.index: row for row in rows}
    for event in events:
        if event.get("overlap_status") == "already_imported":
            seen_event_groups.add(event["event_group_id"])
            continue
        codes = event.get("decision_codes") or []
        if event["status"] not in {"needs_user_decision", "needs_valuation"} and not codes:
            continue
        if not codes:
            codes = sorted(
                {
                    code
                    for index in event["source_rows"]
                    for code in rows_by_index[index].decision_codes
                }
            )
        for code in codes:
            items.append(
                {
                    "decision_code": code,
                    "kind": event["kind"],
                    "event_group_id": event["event_group_id"],
                    "source_rows": event["source_rows"],
                    "coins": sorted(
                        {
                            rows_by_index[index].coin or ""
                            for index in event["source_rows"]
                            if rows_by_index[index].coin
                        }
                    ),
                    "executed_at": event.get("executed_at"),
                    "message": _row_decision_message(code),
                }
            )
        seen_event_groups.add(event["event_group_id"])
    for row in rows:
        if not row.requires_user_decision:
            continue
        if row.event_group_id and row.event_group_id in seen_event_groups:
            continue
        for code in row.decision_codes or ["user_decision_required"]:
            items.append(
                {
                    "decision_code": code,
                    "kind": "ROW",
                    "event_group_id": row.event_group_id,
                    "source_rows": [row.index],
                    "coins": [row.coin] if row.coin else [],
                    "executed_at": row.executed_at.isoformat() if row.executed_at else None,
                    "message": _row_decision_message(code),
                }
            )
    items.sort(key=lambda item: (item["source_rows"][0], item["decision_code"]))
    return items


def _row_to_preview(row: ParsedBinanceRow) -> dict:
    """Adapt a Binance row to the existing preview row shape with safe fields."""
    warnings = list(row.warnings)
    for code in row.decision_codes:
        warnings.append(_row_decision_message(code))
    return {
        "index": row.index,
        "section": row.operation or "Bilinmeyen işlem",
        "status": row.status,
        "transaction_type": row.classification[:20],
        "executed_at": row.executed_at,
        "symbol": row.coin,
        "description": row.remark_safe,
        "quantity": float(abs(row.change)) if row.change is not None else None,
        "unit_price": None,
        "fee": 0,
        "currency": None,
        "fx_rate_file": None,
        "cash_amount": None,
        "ibkr_realized_pl": None,
        "instrument_id": None,
        "instrument_symbol": None,
        "transfer_source_currency": None,
        "transfer_dest_currency": None,
        "fee_currency": None,
        "duplicate_possible": row.duplicate_kind is not None,
        "warnings": warnings,
        "errors": list(row.errors),
        # Never include User ID or raw wallet references; safe fields live below.
        "raw": {},
        "source_row_number": row.index,
        "account": row.account,
        "operation": row.operation,
        "coin": row.coin,
        "change": _decimal_text(row.change),
        "classification": row.classification,
        "ledger_effect": row.ledger_effect,
        "event_group_id": row.event_group_id,
        "requires_user_decision": row.requires_user_decision,
        "decision_codes": list(row.decision_codes),
        "remark_safe": row.remark_safe,
        "identity_strength": row.identity_strength,
        "duplicate_kind": row.duplicate_kind,
        "reward_category": row.reward_category,
        "overlap_status": row.overlap_status,
    }
