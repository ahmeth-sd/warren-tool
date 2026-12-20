# MarketScope AI — Ajan Kuralları

MarketScope AI: local-first kişisel yatırım araştırma ve teknik analiz uygulaması (Python/FastAPI + SQLite; React/TS/Vite; Gemini).

## Oturum ve Token
Yeni bir oturumda varsayılan olarak tüm kod tabanını keşfetme. Önce STATUS.md ve ROADMAP.md üzerinden mevcut durumu belirle. Yalnızca görevle ilgili dosyaları hedefli olarak incele. Kullanıcı açıkça kapsamlı audit istemedikçe bütün projeyi tarama.

- İlgisizken tarama: `.venv`, `venv`, `node_modules`, `dist`, `build`, `.pytest_cache`, `.mypy_cache`, `__pycache__`, coverage, `*.db*`, yedek, log, büyük OHLCV/data. Recursive listeleme yapma.
- Büyük dosyayı baştan sona okuma; grep ve hedefli satır aralığı kullan, aynı dosyayı tekrar okuma. Önce modül yapısını keşfet. Test çıktısında yalnız hata/özet ver.
- Komutlar: `/start`, `/milestone <hedef>`, `/audit`, `/finish` (`.opencode/commands/`).

## Yığın, Mimari ve Güvenlik
- **Stack:** Python 3.12+/`uv`/FastAPI/SQLAlchemy/Alembic/SQLite WAL, `yfinance`, `google-genai`; Vite/React/TS/Tailwind/Lightweight Charts 5.x/Vitest.
- **Sınırlar:** İndikatör ve destek/direnç yalnız backend'de deterministik hesaplanır (frontend/LLM hesaplamaz); Gemini yalnız doğrulanmış kompakt snapshot'ı yorumlar, sync AI tetiklemez; enstrüman `(symbol, exchange, currency)` + doğrulanmış `provider_symbol`; bozuk/eksik OHLCV sessizce kabul edilmez, `4h`/resampling yok; `.env`, API anahtarı, secret ve kişisel hesap/bakiye koda, loga, LLM promptuna veya Git'e yazılmaz.
- **Kullanıcı DB'si:** `backend/data/marketscope.db` ve `backups/` git dışıdır; silme/üzerine yazma/migration öncesi kullanıcı onayı + `app.db.backup` ve `PRAGMA integrity_check` şarttır; testler izole/geçici DB kullanır, eski rapor/veriler silinmez.

## Çalışma, Test ve Git
- Kapsam dışına çıkma; mevcut mimari/desene uy, kullanıcı değişikliklerini koru. Onaylı kararları (`docs/DECISIONS.md`) yeni çelişki yoksa tartışma; kullanıcı onayı olmadan sonraki göreve/milestone'a geçme.
- API'si belirsiz kütüphanelerde (`lightweight-charts` 5.x, `google-genai` vb.) Context7'yi `docs/AI_TOOLS.md`'ye göre kullan; basit işte çağırma.
- **Doğrulama:** backend `uv run ruff check .` + `uv run pytest`; frontend `npx tsc --noEmit`, lint, `npm test` (gerekirse build). Test atlama/gevşetme yok; gerçek sonuçları raporla, başarısızı başarılı gösterme.
- Yeni karar `docs/DECISIONS.md`; iş bitimi `docs/STATUS.md`. **Commit/push yapma** (kullanıcı istemedikçe); değişen dosyaları, test sonuçlarını ve gerekliyse commit önerisini raporla.

## Dokümantasyon
`docs/`: `STATUS.md` (güncel durum), `ROADMAP.md` (milestone), `ARCHITECTURE.md`, `PRODUCT_BRIEF.md`, `DECISIONS.md` (ADR), `AI_WORKFLOW.md`, `AI_TOOLS.md`, `M7_PLAN.md`. Ayrıntıları gerektiğinde hedefli oku; bu dosyaya kopyalama.
