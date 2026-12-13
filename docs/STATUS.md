# MarketScope AI — Proje Durumu (`STATUS.md`)

**Son Güncelleme:** 2026-12-13  
**Aktif Aşama:** `M0` (`M0.1b — Backend Foundation` Tamamlandı)

---

## 1. Tamamlanan İşler
- [x] Mimari planlama ve MVP kapsam analizi onaylandı.
- [x] Context7 MCP eklentisi (`antigravity-plugins-partners/plugin/context7`) kuruldu ve doğrulandı.
- [x] `docs/AI_TOOLS.md` oluşturuldu ve korundu.
- [x] Kalıcı proje hafızası oluşturuldu: `AGENTS.md`, `docs/PRODUCT_BRIEF.md`, `docs/ARCHITECTURE.md`, `docs/DECISIONS.md`, `docs/ROADMAP.md`, `docs/STATUS.md`, `docs/AI_WORKFLOW.md` ve `.agents/skills/`.
- [x] `M0.1a`: Git deposu başlatıldı (`c069c50`), `.gitignore` ve ilk dokümantasyon commit'i oluşturuldu.
- [x] `M0.1b`: Backend temeli (`uv`, `pyproject.toml`, `uv.lock`, `core/config.py`, `core/logging.py`, `db/session.py` SQLite WAL + FK, `app/main.py`, `/api/health`, `/api/health/ready`, `.env.example`, `README.md`, 9 adet `pytest` testi ve `ruff` doğrulamaları) tamamlandı.

## 2. Sıradaki Önerilen Görev
- **Hedef:** `M0.2 — Frontend Foundation (Vite + React + TypeScript + Tailwind + Vitest)`
- **Önkoşul:** `M0.1b` commit'i ve kullanıcı onayı.
- **Kapsam:** `frontend/` iskeleti, API proxy, temel sağlık durumu kontrolü / smoke testi, `tsc --noEmit` ve `vitest` doğrulaması.

## 3. Bekleyen Doğrulamalar (`PENDING VALIDATION`)
1. **Başlangıç 10 enstrüman için `yfinance` sembol eşlemeleri** (özellikle `VWCE` XETRA EUR ve LSE ETF'leri) — M1'de metadata + fiyat verisiyle doğrulanacak ([D-005](DECISIONS.md#d-005-vwce-ve-enstrüman-sembol-eşlemesi)).
2. **`yfinance` `auto_adjust=False` split/dividend davranışı** — M1'de test edilecek ([D-001](DECISIONS.md#d-001-fiyat-düzeltme-politikası-auto_adjustfalse)).
3. **Güncel `lightweight-charts` 5.x çoklu pane detayları** — M3 öncesi Context7 ile doğrulanacak.
4. **Güncel `google-genai` SDK ve varsayılan Gemini model adı** — M4 öncesi Context7 ile doğrulanacak ([D-003](DECISIONS.md#d-003-gemini-rapor-üretimi-ve-ai-soyutlaması)).

## 4. Notlar / Çelişkiler
- `backend/alembic/` kurulumu M1'de ilk 6 çekirdek tablo modelleriyle birlikte eklenecektir (`M0.1b` kapsamında modeller/migrasyonlar kapsam dışı tutuldu).
- Windows sandbox ortamında Starlette `TestClient` (`anyio` socketpair) takılabildiği için `pytest` koşuları sandbox dışı veya normal yerel terminalde `0.12s` sürede tamamlanmaktadır.
