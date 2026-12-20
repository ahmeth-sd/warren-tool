# M7 Implementation Plan — Watchlist & Market Dashboard

> **Durum (2026-12-20): Tamamlandı.** Uygulanan sözleşme: `GET /api/dashboard`, `POST /api/dashboard/sync`, `GET/POST /api/watchlist`, `DELETE /api/watchlist/{instrument_id}`, `PATCH /api/watchlist/reorder`, `GET /api/watchlist/search?q=`. Ayrıntılar ve gerekçeler [D-020](DECISIONS.md#d-020-m7-watchlist-ve-yatırımcı-paneli-mimarisi) ile [ARCHITECTURE.md](ARCHITECTURE.md) Bölüm 8'de, doğrulama sonuçları [STATUS.md](STATUS.md) Bölüm 1'dedir.

## Overview
Transform MarketScope AI from a single-instrument analysis tool into a market dashboard with watchlist management, bulk sync, and AI report integration.

---

## Phase 1: Backend - Watchlist CRUD API

### 1.1 Schemas (`backend/app/api/schemas/watchlist.py`)
- `WatchlistItemRead` - instrument + sort_order + created_at
- `WatchlistItemCreate` - instrument_id
- `WatchlistReorderRequest` - list of {instrument_id, sort_order}
- `WatchlistSearchResult` - instrument_id, symbol, exchange, currency, name, is_in_watchlist

### 1.2 Routes (`backend/app/api/routes/watchlist.py`)
- `GET /api/watchlist` - list watchlist items with instrument details (ordered by sort_order)
- `POST /api/watchlist` - add instrument to watchlist (409 if already exists, 404 if instrument not found)
- `DELETE /api/watchlist/{instrument_id}` - remove from watchlist (204, does not delete instrument/OHLCV)
- `PATCH /api/watchlist/reorder` - bulk update sort_order (atomic transaction)
- `GET /api/instruments/search?q={query}` - search instruments for adding (supports symbol/name)

### 1.3 Service (`backend/app/services/watchlist.py`)
- `list_watchlist(db)` -> list of (WatchlistItem, Instrument)
- `add_to_watchlist(db, instrument_id)` -> WatchlistItem
- `remove_from_watchlist(db, instrument_id)` -> bool
- `reorder_watchlist(db, items: list[tuple[instrument_id, sort_order]])`
- `search_instruments(db, query)` -> list of Instrument

---

## Phase 2: Backend - Dashboard Bulk Endpoint

### 2.1 Schemas (`backend/app/api/schemas/dashboard.py`)
- `DashboardInstrument` - combines instrument, daily/weekly snapshot, sync state, AI report metadata
- `DashboardSummary` - total count, positive/neutral/negative daily/weekly trends, data issues, last sync
- `DashboardResponse` - summary + instruments[]

### 2.2 Routes (`backend/app/api/routes/dashboard.py`)
- `GET /api/dashboard` - single bulk endpoint returning all watchlist data
  - Joins: watchlist_items → instruments → daily snapshot (1d) → weekly snapshot (1wk) → sync_state (1d/1wk) → latest AI report
  - Computes trend classification from snapshots
  - Handles partial failures per instrument (never fails entire response)
  - N+1 query prevention with selectinload

### 2.3 Service (`backend/app/services/dashboard.py`)
- `build_dashboard(db)` -> DashboardResponse
- Reuses `TechnicalAnalysisService` for snapshots
- Efficient queries with single round-trip where possible

---

## Phase 3: Backend - Sync Endpoints

### 3.1 Routes (extend `backend/app/api/routes/instruments.py` or new `sync.py`)
- `POST /api/sync/instrument/{instrument_id}?timeframe=1d` - single instrument sync (delegates to existing sync service)
- `POST /api/sync/watchlist` - bulk sync watchlist (sequential, per-instrument results)
  - Request body: `{ timeframe?: "1d" | "1wk", instrument_ids?: number[] }`
  - Response: array of per-instrument sync results with success/error

---

## Phase 4: Backend - AI Report Metadata

### 4.1 Extend Dashboard Instrument Schema
- `latest_ai_report`: { id, as_of_bar_date, created_at, headline, schema_version, reused } | null
- `has_ai_report`: boolean

---

## Phase 5: Frontend - Dashboard Page

### 5.1 New Components
- `Dashboard.tsx` - main dashboard page (replaces ChartWorkspace as home)
- `DashboardSummary.tsx` - summary cards
- `WatchlistTable.tsx` - sortable, filterable, searchable table
- `WatchlistRow.tsx` - single row with click navigation
- `WatchlistManager.tsx` - add/remove/reorder UI (sidebar or modal)
- `InstrumentQuickView.tsx` - optional detail panel (or navigate to existing detail page)

### 5.2 API Hooks (`frontend/src/api/dashboard.ts`)
- `useDashboard()` - TanStack Query hook for GET /api/dashboard
- `useWatchlistCRUD()` - mutations for add/remove/reorder
- `useSync()` - mutations for single/bulk sync

### 5.3 Routing
- `/` → Dashboard (new home)
- `/instrument/:id` → ChartWorkspace (existing detail page, keep as-is)

---

## Phase 6: Frontend - Integration & Polish

### 6.1 Dashboard Features
- Search/filter by symbol, name, daily trend, weekly trend, data status
- Sort by symbol, price, RSI, daily trend, weekly trend
- Responsive table with horizontal scroll on mobile
- Loading, empty, error, partial error states
- Click row → navigate to `/instrument/:id`

### 6.2 Watchlist Management
- Search instruments (debounced) → add to watchlist
- Remove with confirmation
- Reorder with up/down buttons (drag-drop only if lightweight)

### 6.3 Sync UI
- Per-row sync button (disabled while syncing)
- Bulk sync button with progress
- Toast/inline success/error per instrument
- Auto-refresh dashboard after sync

### 6.4 AI Report Integration
- Column/badge showing latest AI report date/version
- Button to open existing report or generate new one
- Link to full AI report panel on detail page

---

## Phase 7: Tests

### 7.1 Backend Tests
- Watchlist CRUD (list, add, duplicate, remove, reorder, invalid ID)
- Dashboard endpoint (data shape, trends, partial failure, N+1 check)
- Sync endpoints (single, bulk partial failure)
- AI report metadata in dashboard

### 7.2 Frontend Tests
- Dashboard loads
- Watchlist empty state
- Add/remove/reorder
- Search/filter/sort
- Trend display
- Data quality warnings
- Sync actions
- AI report actions
- Responsive behavior

---

## Phase 8: Documentation & Validation

### 8.1 Update Docs
- `docs/ARCHITECTURE.md` - dashboard API, watchlist service
- `docs/DECISIONS.md` - any new decisions
- `docs/STATUS.md` - M7 completion
- `docs/ROADMAP.md` - mark M7 done

### 8.2 Validation
- `uv run pytest -q` (backend)
- `ruff check . && ruff format --check .` (backend)
- `vitest` + `tsc --noEmit` + `eslint` + `vite build` (frontend)
- Browser smoke test

---

## Key Technical Decisions

1. **No new migrations** - WatchlistItem model already exists with all needed fields
2. **Bulk dashboard endpoint** - Single request prevents N+1 on frontend
3. **Trend classification in backend** - Deterministic from snapshot (close vs SMA50/200, MACD, RSI)
4. **Per-instrument error handling** - Dashboard never fails completely
5. **Reuse existing sync service** - No new provider calls from frontend
6. **Existing detail page kept** - `/instrument/:id` remains for deep analysis
7. **No drag-drop library** - Simple up/down buttons for reorder
8. **AI reports on-demand only** - Never auto-generate on dashboard load