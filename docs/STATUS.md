# MarketScope AI — Proje Durumu (`STATUS.md`)

**Son Güncelleme:** 2026-12-13  
**Aktif Aşama:** `Pre-M0` (Dokümantasyon ve Agent Sistemi Tamamlandı — M0 Onayı Bekleniyor)

---

## 1. Tamamlanan İşler
- [x] Mimari planlama ve MVP kapsam analizi onaylandı.
- [x] Context7 MCP eklentisi (`antigravity-plugins-partners/plugin/context7`) kuruldu ve doğrulandı.
- [x] `docs/AI_TOOLS.md` oluşturuldu ve korundu.
- [x] Kalıcı proje hafızası oluşturuldu: `AGENTS.md`, `docs/PRODUCT_BRIEF.md`, `docs/ARCHITECTURE.md`, `docs/DECISIONS.md`, `docs/ROADMAP.md`, `docs/STATUS.md`, `docs/AI_WORKFLOW.md` ve `.agents/skills/`.

## 2. Sıradaki Önerilen Görev
- **Hedef:** `M0.1 — Repository ve Git Temeli + Backend İskeleti`
- **Önkoşul:** Kullanıcıdan M0 başlangıç onayı.
- **Kapsam (Öneri):** `git init`, `.gitignore`, `.env.example`, `backend/pyproject.toml` (`uv`), `backend/app/main.py` (`/api/health`), `core/config.py`, `db/session.py` (SQLite WAL) ve ilk testler (`pytest`, `ruff`).

## 3. Bekleyen Doğrulamalar (`PENDING VALIDATION`)
1. **Başlangıç 10 enstrüman için `yfinance` sembol eşlemeleri** (özellikle `VWCE` XETRA EUR ve LSE ETF'leri) — M1'de metadata + fiyat verisiyle doğrulanacak ([D-005](DECISIONS.md#d-005-vwce-ve-enstrüman-sembol-eşlemesi)).
2. **`yfinance` `auto_adjust=False` split/dividend davranışı** — M1'de test edilecek ([D-001](DECISIONS.md#d-001-fiyat-düzeltme-politikası-auto_adjustfalse)).
3. **Güncel `lightweight-charts` 5.x çoklu pane detayları** — M3 öncesi Context7 ile doğrulanacak.
4. **Güncel `google-genai` SDK ve varsayılan Gemini model adı** — M4 öncesi Context7 ile doğrulanacak ([D-003](DECISIONS.md#d-003-gemini-rapor-üretimi-ve-ai-soyutlaması)).

## 4. Notlar / Çelişkiler
- Henüz Git deposu başlatılmadı (`git init` M0.1'de yapılacak).
- Uygulama kodu veya bağımlılık dosyaları henüz oluşturulmadı.
