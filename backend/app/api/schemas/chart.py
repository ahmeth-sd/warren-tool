"""Response schema for the read-only chart-data endpoint.

Re-exports the canonical chart contract defined in ``app.analysis.chart_data``
so the engine and the API share one versioned definition.
"""

from app.analysis.chart_data import ChartDataSnapshot

ChartDataSnapshotRead = ChartDataSnapshot

__all__ = ["ChartDataSnapshot", "ChartDataSnapshotRead"]
