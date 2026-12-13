"""Response schema for the technical analysis endpoint.

Re-exports the single canonical snapshot schema defined in
``app.analysis.snapshot`` so the API and future AI report inputs share one
versioned contract instead of two drifting copies.
"""

from app.analysis.snapshot import TechnicalAnalysisSnapshot

TechnicalAnalysisSnapshotRead = TechnicalAnalysisSnapshot

__all__ = ["TechnicalAnalysisSnapshot", "TechnicalAnalysisSnapshotRead"]
