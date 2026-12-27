"""Minimal import adapter registry for IBKR and Binance CSV flows.

Adapters own provider detection, parsing, previews and commit capability.
They deliberately keep provider-specific preview/commit DTOs inside the
existing modules instead of forcing a common domain model.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from sqlalchemy.orm import Session

from app.services import binance_commit, binance_import, broker_import


class ImportAdapter(Protocol):
    broker: str
    commit_enabled: bool

    def detect(self, data: bytes) -> bool: ...

    def parse(self, data: bytes) -> tuple[Any, str]: ...

    def build_preview(
        self,
        session: Session,
        parsed: Any,
        *,
        file_name: str,
        file_hash: str | None = None,
    ) -> dict[str, Any]: ...

    def ensure_committable(self) -> None: ...

    def commit(
        self,
        session: Session,
        parsed: Any,
        *,
        file_hash: str,
        body: Mapping[str, Any],
        file_name: str,
        file_size: int,
    ) -> dict[str, Any]: ...


@dataclass(frozen=True, slots=True)
class ParsedImport:
    adapter: ImportAdapter
    parsed: Any
    file_hash: str


class BinanceImportAdapter:
    broker = "BINANCE"
    commit_enabled = True

    def detect(self, data: bytes) -> bool:
        return binance_import.is_binance_csv(data)

    def parse(self, data: bytes) -> tuple[Any, str]:
        return binance_import.parse_binance_csv(data)

    def build_preview(
        self,
        session: Session,
        parsed: Any,
        *,
        file_name: str,
        file_hash: str | None = None,
    ) -> dict[str, Any]:
        effective_hash = file_hash or getattr(parsed, "file_hash", "") or ""
        return binance_commit.build_preview(
            session,
            parsed,
            file_hash=effective_hash,
            file_name=file_name,
        )

    def ensure_committable(self) -> None:
        return None

    def commit(
        self,
        session: Session,
        parsed: Any,
        *,
        file_hash: str,
        body: Mapping[str, Any],
        file_name: str,
        file_size: int,
    ) -> dict[str, Any]:
        return binance_commit.commit_import(
            session,
            parsed,
            file_hash=file_hash,
            body=dict(body),
            file_name=file_name,
            file_size=file_size,
        )


class IBKRImportAdapter:
    """IBKR is the fallback CSV parser; unsupported formats fail there."""

    broker = "IBKR"
    commit_enabled = True

    def detect(self, data: bytes) -> bool:
        del data
        return True

    def parse(self, data: bytes) -> tuple[Any, str]:
        return broker_import.parse_broker_csv(data)

    def build_preview(
        self,
        session: Session,
        parsed: Any,
        *,
        file_name: str,
        file_hash: str | None = None,
    ) -> dict[str, Any]:
        del file_name, file_hash
        return broker_import.build_preview(session, parsed)

    def ensure_committable(self) -> None:
        return None

    def commit(
        self,
        session: Session,
        parsed: Any,
        *,
        file_hash: str,
        body: Mapping[str, Any],
        file_name: str,
        file_size: int,
    ) -> dict[str, Any]:
        decisions = {
            int(item["index"]): broker_import.ImportDecision(
                index=int(item["index"]),
                include=bool(item.get("include", True)),
                quantity=item.get("quantity"),
                unit_price=item.get("unit_price"),
                fee=item.get("fee"),
                fx_rate=item.get("fx_rate"),
                instrument_id=item.get("instrument_id"),
                transaction_type=item.get("transaction_type"),
            )
            for item in body.get("rows", [])
        }
        account_by_currency = {
            str(key).upper(): int(value)
            for key, value in body.get("account_by_currency", {}).items()
        }
        return broker_import.commit_import(
            session,
            parsed,
            file_hash=file_hash,
            account_by_currency=account_by_currency,
            decisions=decisions,
            allow_duplicate_indexes={
                int(value) for value in body.get("allow_duplicate_indexes", [])
            },
            file_name=file_name,
            file_size=file_size,
        )


BINANCE_ADAPTER = BinanceImportAdapter()
IBKR_ADAPTER = IBKRImportAdapter()
# Order matters: Binance is detected by header, IBKR is the controlled fallback.
_ADAPTERS: tuple[ImportAdapter, ...] = (BINANCE_ADAPTER, IBKR_ADAPTER)


def detect_adapter(data: bytes) -> ImportAdapter:
    for adapter in _ADAPTERS:
        if adapter.detect(data):
            return adapter
    raise broker_import.BrokerImportError(
        "Dosya formatı tanınmadı. IBKR Activity Statement veya Activity Flex Query CSV bekleniyor."
    )


def parse_import(data: bytes) -> ParsedImport:
    adapter = detect_adapter(data)
    parsed, file_hash = adapter.parse(data)
    return ParsedImport(adapter=adapter, parsed=parsed, file_hash=file_hash)
