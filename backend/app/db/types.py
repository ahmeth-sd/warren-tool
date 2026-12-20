"""Exact decimal storage for SQLite without floating-point round trips.

SQLite has no native decimal type; SQLAlchemy's ``Numeric`` falls back to
REAL and emits precision warnings.  Portfolio amounts are stored as scaled
64-bit integers instead so arithmetic stays exact end to end.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import BigInteger
from sqlalchemy.types import TypeDecorator


class ScaledDecimal(TypeDecorator[Decimal]):
    """Store a Decimal as an integer scaled by ``10 ** scale``."""

    impl = BigInteger
    cache_ok = True

    def __init__(self, scale: int = 8) -> None:
        super().__init__()
        self.scale = scale
        self._factor = Decimal(10) ** scale

    def process_bind_param(self, value: object, dialect: object) -> int | None:
        if value is None:
            return None
        decimal_value = value if isinstance(value, Decimal) else Decimal(str(value))
        scaled = (decimal_value * self._factor).to_integral_value(rounding=ROUND_HALF_UP)
        return int(scaled)

    def process_result_value(self, value: object, dialect: object) -> Decimal | None:
        if value is None:
            return None
        return Decimal(int(value)) / self._factor
