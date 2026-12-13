# MarketScope AI — Proje Durumu (`STATUS.md`)

**Son Güncelleme:** 2026-12-13  
**Aktif Aşama:** `M1.1` (`M1.1 — Veritabanı Katmanı` Tamamlandı)

---

## 1. Tamamlanan İşler
- [x] Mimari planlama ve MVP kapsam analizi onaylandı.
- [x] Context7 MCP eklentisi (`antigravity-plugins-partners/plugin/context7`) kuruldu ve doğrulandı.
- [x] `docs/AI_TOOLS.md` oluşturuldu ve korundu.
- [x] Kalıcı proje hafızası oluşturuldu: `AGENTS.md`, `docs/PRODUCT_BRIEF.md`, `docs/ARCHITECTURE.md`, `docs/DECISIONS.md`, `docs/STATUS.md`, `docs/AI_WORKFLOW.md` ve `.agents/skills/`.
- [x] `M0.1a`: Git deposu başlatıldı (`c069c50`), `.gitignore` ve ilk dokümantasyon commit'i oluşturuldu.
- [x] `M0.1b`: Backend temeli (`uv`, `pyproject.toml`, `uv.lock`, `core/config.py`, `core/logging.py`, `db/session.py` SQLite WAL + FK, `app/main.py`, `/api/health`, `/api/health/ready`, `.env.example`, `README.md`, 9 adet `pytest` testi ve `ruff` doğrulamaları) tamamlandı.
- [x] `M0.2`: Frontend Foundation (`Vite + React + TypeScript + Tailwind + Vitest`) tamamlandı. 6 adet test, `tsc --noEmit`, `vitest`, `eslint`, `vite build` tüm başarılı. Canlı backend‑frontend entegrasyonu smoke testi 4/4 doğrulandı.
- [x] `M1.1`: Veritabanı Katmanı tamamlandı. Alembic bootstrap (`0001_baseline`), `0002_identity_watchlist` ve `0003_market_data_reports` migration'ları; 6 çekirdek tablo (`instruments`, `instrument_provider_mappings`, `watchlist_items`, `ohlcv_bars`, `sync_states`, `ai_reports`), naming convention, `ON DELETE RESTRICT` FK'ler, composite PK/unique/CHECK constraint'leri ve indexler. `pytest`, `ruff check` ve geçici SQLite DB üzerinde upgrade/current/check/downgrade doğrulamaları başarılı.

## 2. Sıradaki Önerilen Görev
- **Hedef:** `M1.2 — Provider & Sync`
- **Önkoşul:** `M1.1` tamamlanmıştır.
- **Kapsam:** `MarketDataProvider` soyut arayüzü ve `YahooFinanceProvider` adaptörü, başlangıçtaki 10 enstrümanın metadata ve tarihsel veriyle doğrulaması, watchlist CRUD, OHLCV artımlı senkronizasyon, 6 saatlik TTL cache ve manuel yenileme endpoint'i. M1.2 henüz başlamamıştır.

## 3. Bekleyen Doğrulama (`PENDING VALIDATION`)
1. **Başlangıç 10 enstrüman için `yfinance` sembol eşlemeleri** (özellikle `VWCE` XETRA EUR ve LSE ETF'leri) — M1'de metadata + fiyat verisiyle doğrulanacak ([D-005](DECISIONS.md#d-005-vwce-ve-enstrüman-sembol-eşlemesi)).
2. **`yfinance` `auto_adjust=False` split/dividend davranışı** — M1'de test edilecek ([D-001](DECISIONS.md#d-001-fiyat-düzeltme-politikası-auto_adjustfalse)).
3. **Güncel `lightweight-charts` 5.x çoklu pane detayları** — M3 öncesi Context7 ile doğrulanacak.
4. **Güncel `google-genai` SDK ve varsayılan Gemini model adı** — M4 öncesi Context7 ile doğrulanacak ([D-003](DECISIONS.md#d-003-gemini-rapor-üretimi-ve-ai-soyutlaması)).

## 4. Notlar / Çelişkiler
- `backend/alembic/` kurulumu ve 6 çekirdek tablo `M1.1` kapsamında eklendi; `M1.2` sağlayıcı/senkronizasyon katmanıyla başlayacaktır.
- Windows sandbox ortamında Starlette `TestClient` (`anyio` socketpair) takılabildiği için `pytest` koşuları sandbox dışı veya normal yerel terminalde `0.12s` sürede tamamlanmaktadır.