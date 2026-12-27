"""Domain ORM models."""

from app.db.models.ai_report import AIReport
from app.db.models.fx_rate import FxRate
from app.db.models.instrument import Instrument
from app.db.models.investor import (
    DecisionEntry,
    DecisionRevision,
    InvestorProfileRevision,
    InvestorSettings,
    PromptDismissal,
)
from app.db.models.manual_asset import ManualAsset, ManualAssetValuation
from app.db.models.ohlcv_bar import OHLCVBar
from app.db.models.portfolio import (
    ImportBatch,
    ImportCandidateMatch,
    ImportSourceRow,
    PortfolioAccount,
    PortfolioTransaction,
)
from app.db.models.portfolio_review import PortfolioReviewReport
from app.db.models.provider_mapping import InstrumentProviderMapping
from app.db.models.sync_state import SyncState
from app.db.models.watchlist import WatchlistItem

__all__ = [
    "AIReport",
    "DecisionEntry",
    "DecisionRevision",
    "FxRate",
    "Instrument",
    "InstrumentProviderMapping",
    "ImportBatch",
    "ImportCandidateMatch",
    "ImportSourceRow",
    "InvestorProfileRevision",
    "InvestorSettings",
    "ManualAsset",
    "ManualAssetValuation",
    "OHLCVBar",
    "PortfolioAccount",
    "PortfolioReviewReport",
    "PortfolioTransaction",
    "PromptDismissal",
    "SyncState",
    "WatchlistItem",
]
