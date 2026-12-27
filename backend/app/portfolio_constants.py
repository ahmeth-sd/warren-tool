"""Shared constants for the M8 portfolio domain."""

from __future__ import annotations

from typing import Final

SUPPORTED_CURRENCIES: Final[tuple[str, ...]] = ("TRY", "USD", "EUR")
DEFAULT_DISPLAY_CURRENCY: Final[str] = "TRY"

# Portfolio prices and current FX rates come from daily (1d) bars.  Five
# calendar days matches the existing M7 dashboard daily staleness rule and
# tolerates a weekend plus one market holiday without hiding genuinely old
# valuations.
PORTFOLIO_STALE_AFTER_DAYS: Final[int] = 5

TRANSACTION_TYPES: Final[tuple[str, ...]] = (
    "BUY",
    "SELL",
    "DEPOSIT",
    "WITHDRAWAL",
    "FEE",
    "DIVIDEND",
    "TRANSFER",
    "OPENING_BALANCE",
    "SWAP",
    "SMALL_ASSET_EXCHANGE",
    "REWARD",
    "ASSET_TRANSFER_IN",
    "ASSET_TRANSFER_OUT",
    "EXTERNAL_TRANSFER_IN",
    "EXTERNAL_TRANSFER_OUT",
    "TOKEN_MIGRATION_IN",
    "TOKEN_MIGRATION_OUT",
)
LEGACY_EDITABLE_TRANSACTION_TYPES: Final[frozenset[str]] = frozenset(
    {"BUY", "SELL", "DEPOSIT", "WITHDRAWAL", "FEE", "DIVIDEND"}
)
CASH_ONLY_TRANSACTION_TYPES: Final[frozenset[str]] = frozenset({"DEPOSIT", "WITHDRAWAL", "FEE"})
ASSET_REQUIRED_TRANSACTION_TYPES: Final[frozenset[str]] = frozenset(
    {
        "BUY",
        "SELL",
        "OPENING_BALANCE",
        "SWAP",
        "SMALL_ASSET_EXCHANGE",
        "REWARD",
        "ASSET_TRANSFER_IN",
        "ASSET_TRANSFER_OUT",
        "EXTERNAL_TRANSFER_IN",
        "EXTERNAL_TRANSFER_OUT",
        "TOKEN_MIGRATION_IN",
        "TOKEN_MIGRATION_OUT",
    }
)
DUAL_ASSET_TRANSACTION_TYPES: Final[frozenset[str]] = frozenset(
    {"BUY", "SELL", "SWAP", "SMALL_ASSET_EXCHANGE"}
)
FEE_ASSET_TRANSACTION_TYPES: Final[frozenset[str]] = frozenset({"BUY", "SELL", "SWAP"})
REWARD_VALUATION_METHODS: Final[tuple[str, ...]] = (
    "verified_price",
    "manual_value",
    "zero_cost",
)
# Explicit settlement-asset conversion assumptions.  USDT is valued at 1 USD
# by the M10.1 accounting decision; this is an assumption, not a market rate.
SETTLEMENT_CONVERSION_METHODS: Final[tuple[str, ...]] = ("PEG_ASSUMPTION",)

# Small Asset Exchange valuation is optional: when known it is a positive USD
# value verified manually or from a verified price; unknown stays NULL (never 0).
SMALL_ASSET_VALUATION_METHODS: Final[tuple[str, ...]] = (
    "verified_price",
    "manual_value",
)
# Internal account-to-account asset transfer pair.
ASSET_TRANSFER_TYPES: Final[frozenset[str]] = frozenset({"ASSET_TRANSFER_IN", "ASSET_TRANSFER_OUT"})
EXTERNAL_TRANSFER_TYPES: Final[frozenset[str]] = frozenset(
    {"EXTERNAL_TRANSFER_IN", "EXTERNAL_TRANSFER_OUT"}
)
TOKEN_MIGRATION_TYPES: Final[frozenset[str]] = frozenset(
    {"TOKEN_MIGRATION_IN", "TOKEN_MIGRATION_OUT"}
)
PAIRED_TRANSFER_TYPES: Final[frozenset[str]] = ASSET_TRANSFER_TYPES | TOKEN_MIGRATION_TYPES
TRANSFER_SEMANTIC_TYPES: Final[frozenset[str]] = (
    ASSET_TRANSFER_TYPES | EXTERNAL_TRANSFER_TYPES | TOKEN_MIGRATION_TYPES
)

# Crypto instruments use a dedicated canonical identity; stablecoins remain
# separate tradable assets and are never silently treated as 1:1 USD cash.
CRYPTO_ASSET_TYPE: Final[str] = "crypto"
CRYPTO_EXCHANGE: Final[str] = "CRYPTO"
CRYPTO_CURRENCY: Final[str] = "USD"
CRYPTO_TIMEZONE: Final[str] = "UTC"

OPERATION_LABELS_TR: Final[dict[str, str]] = {
    "BUY": "Alış",
    "SELL": "Satış",
    "DEPOSIT": "Para Yatırma",
    "WITHDRAWAL": "Para Çekme",
    "FEE": "Ücret",
    "DIVIDEND": "Temettü",
    "TRANSFER": "Hesaplar Arası Transfer",
    "OPENING_BALANCE": "Açılış Bakiyesi",
    "SWAP": "Takas (Swap)",
    "SMALL_ASSET_EXCHANGE": "Küçük Varlık Takası (BNB)",
    "REWARD": "Ödül Geliri",
    "ASSET_TRANSFER_IN": "Varlık Transferi (Giriş)",
    "ASSET_TRANSFER_OUT": "Varlık Transferi (Çıkış)",
    "EXTERNAL_TRANSFER_IN": "Dış Cüzdan Transferi (Giriş)",
    "EXTERNAL_TRANSFER_OUT": "Dış Cüzdan Transferi (Çıkış)",
    "TOKEN_MIGRATION_IN": "Token Migration (Giriş)",
    "TOKEN_MIGRATION_OUT": "Token Migration (Çıkış)",
}

MANUAL_ASSET_TYPES: Final[tuple[str, ...]] = ("gold", "ppf", "other")
ACCOUNT_TYPES: Final[tuple[str, ...]] = ("broker", "bank", "crypto", "manual", "other")

# Provider symbols verified format for yfinance FX pairs: quote currency per
# 1 base currency unit.
FX_PROVIDER_PAIRS: Final[tuple[tuple[str, str, str], ...]] = (
    ("USD", "TRY", "USDTRY=X"),
    ("EUR", "TRY", "EURTRY=X"),
    ("EUR", "USD", "EURUSD=X"),
)

# Stored decimal scales (quantities/prices/fees use 1e-8, FX rates 1e-10).
DECIMAL_SCALE: Final[int] = 8
FX_SCALE: Final[int] = 10
