"""Provider-specific instrument symbol mappings."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.db.models.instrument import Instrument


class InstrumentProviderMapping(Base):
    """Map a canonical instrument to a provider-specific symbol."""

    __tablename__ = "instrument_provider_mappings"
    __table_args__ = (
        UniqueConstraint("provider_name", "provider_symbol"),
        UniqueConstraint("instrument_id", "provider_name"),
        CheckConstraint(
            "is_verified = 0 OR verified_at IS NOT NULL",
            name="verified_at_required",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    instrument_id: Mapped[int] = mapped_column(
        ForeignKey("instruments.id", ondelete="RESTRICT"),
        nullable=False,
    )
    provider_name: Mapped[str] = mapped_column(String(50), nullable=False)
    provider_symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    is_verified: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false(),
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    instrument: Mapped[Instrument] = relationship(back_populates="provider_mappings")

    @property
    def is_sync_eligible(self) -> bool:
        """Return whether this mapping may be used for synchronization."""
        return self.is_verified and self.instrument.is_active
