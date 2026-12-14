# MarketScope AI — Proje Durumu (`STATUS.md`)

**Son Güncelleme:** 2026-12-14  
**Aktif Aşama:** `M4` (`M3 — Frontend Charting` tamamlandı; sıradaki aşama M4)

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
- [x] `M1.2`: Provider & Sync tamamlandı. `MarketDataProvider` arayüzü ve `YahooFinanceProvider` (`auto_adjust=False`, ham OHLC + ayrı `Adj Close`), 10 enstrüman seed'i (tüm mapping'ler başlangıçta doğrulanmamış), metadata + tarihsel örnekle mapping doğrulama, OHLCV normalizasyon/doğrulama, incremental sync + upsert, 6 saat TTL cache ve `refresh=true` bypass, aynı `(instrument_id, timeframe)` için süreç içi eşzamanlılık koruması, hata durumunda mevcut barların korunması ve enstrüman/bar/sync/mapping-doğrulama API uçları eklendi. Yahoo'nun Pazartesi etiketli haftalık barları, aynı haftanın günlük barlarından bulunan gerçek son işlem gününe yeniden zamanlanır; haftalık OHLCV değerleri değiştirilmez. Testler gerçek internet isteği olmadan fake/stub provider kullanır; geçici DB'de migration ve seed idempotency doğrulandı, kullanıcı DB'si değişmedi.
- [x] `M2`: Teknik Analiz Motoru tamamlandı. Saf Python deterministik indikatörler (SMA 20/50/200, EMA 12/26/50 EMA20 hariç, RSI 14 Wilder, MACD 12/26/9, Bollinger 20/2 popülasyon, ATR 14 Wilder), 5/5 pivot + tolerans kümelemeli (`max(%1, 0.5×ATR)`, son 250 bar) bölge bazlı destek/direnç, sürümlü `TechnicalAnalysisSnapshot` (`1.0.0`) ve `GET /api/instruments/{id}/analysis` eklendi. Snapshot yalnızca saklı `1d` ham OHLC kullanır (`adj_close` hesapta yok, D-001), provider/sync çağırmaz; analiz girdisi finite/OHLC/volume/adj_close doğrulamasından geçer ve bozuk kayıt snapshot üretmek yerine açık hataya dönüşür; değerler yalnızca snapshot'ta 6 ondalığa yuvarlanır. Yeterlilik: 0 bar `insufficient`, 1–199 `partial`, 200+ `sufficient` (`null` + kodlu uyarılar). 79 analiz testi dahil toplam `pytest` 172 geçti, `ruff check`/`ruff format --check` temiz. Snapshot JSON boyutu ölçüldü: 1227–1705 karakter (char/4 ≈ 307–426 token tahmini), 1200 token hedefinin altında. Yeni migration/tablo yok; kullanıcı DB'sine dokunulmadı. Yöntem kararları [D-007](DECISIONS.md#d-007-m2-teknik-analiz-motoru-yöntemleri) olarak kayıtlı; O-003 kapatıldı.

- [x] `M3`: Frontend Charting tamamlandı. Salt-okunur `GET /api/instruments/{id}/chart-data?timeframe=1d|1wk&limit=1..5000` eklendi; indikatörler tüm saklı geçmişte M2 fonksiyonlarıyla hesaplanıp son `limit` bara dilimleniyor, seriler `bars` ile hizalı ve ısınma dönemleri `null`. S/R seçili timeframe'in son 250 barından, snapshot ile aynı `nearest_zones` yardımcısıyla en yakın 3+3 bölge olarak dönüyor. `1d` için `/analysis` parity testi var; M2 snapshot/şema/endpoint değişmedi, migration yok. Frontend'de Lightweight Charts `5.4.0` ile tek chart + 4 pane (fiyat, hacim, RSI, MACD), SMA 20/50/200, EMA 12/26/50, Bollinger, S/R fiyat çizgileri, Türkçe enstrüman/timeframe/toggle/loading/error/empty/insufficient durumları, `autoSize` ve `chart.remove()` cleanup eklendi. Backend `pytest` 187 geçti; `ruff check`/`ruff format --check` temiz. Frontend 26 test geçti; `typecheck`, `lint`, `build` temiz. Gerçek backend + geçici DB ile AAPL/MSFT günlük/haftalık, overlay/pane toggle, resize ve unmount smoke testleri konsol hatasız doğrulandı. Kullanıcı DB'sine dokunulmadı; commit/push yapılmadı.

## 2. Sıradaki Önerilen Görev
- **Hedef:** `M4 — AI Reports`
- **Önkoşul:** `M1.2`, `M2` ve `M3` tamamlanmıştır.
- **Kapsam:** Gemini rapor üretimi, doğrulanmış kompakt snapshot girdisi, rapor saklama/görüntüleme. AI promptuna kişisel/hesap bilgisi gönderilmez; model adı ve SDK Context7 ile doğrulanacaktır ([D-003](DECISIONS.md#d-003-gemini-rapor-üretimi-ve-ai-soyutlaması), O-004).

## 3. Bekleyen Doğrulama (`PENDING VALIDATION`)
1. **Avrupa mapping düzeltmeleri** — 2026-12-13 geçici DB denetiminde düz aday sembollerle SMH, SPY, QQQ, NVDA, AAPL ve MSFT metadata + tarihsel veriyle eşleşti. VWRA, VUAA, CSPX ve VWCE düz sembolleri Yahoo tarafından tanınmadığı için **doğrulanmamış/açık** kaldı; düzeltilmiş provider sembolleri ([D-005](DECISIONS.md#d-005-vwce-ve-enstrüman-sembol-eşlemesi)) metadata + tarihsel veriyle doğrulanmadan senkronizasyona açılmayacak. Seed tüm mapping'leri doğrulanmamış oluşturur; kullanıcı DB'sinde doğrulama ayrıca endpoint ile yapılmalıdır.
2. **`yfinance` `auto_adjust=False` split/dividend davranışı** — M1'de test edilecek ([D-001](DECISIONS.md#d-001-fiyat-düzeltme-politikası-auto_adjustfalse)).
3. **`lightweight-charts` 5.x çoklu pane detayları** — **Kapandı (M3).** `5.4.0` kuruldu; v5 `addSeries(definition, options, paneIndex)`, `panes()/setVisible/setStretchFactor`, `createPriceLine`, `autoSize` ve `remove()` resmî tipler/dokümanla doğrulandı ve uygulandı.
4. **Güncel `google-genai` SDK ve varsayılan Gemini model adı** — M4 öncesi Context7 ile doğrulanacak ([D-003](DECISIONS.md#d-003-gemini-rapor-üretimi-ve-ai-soyutlaması)).

## 4. Notlar / Çelişkiler
- `backend/alembic/` kurulumu ve 6 çekirdek tablo `M1.1` kapsamında eklendi; `M1.2` sağlayıcı/senkronizasyon katmanı tamamlandı ve yeni migration gerekmedi; `M2` de migration'sız tamamlandı (analiz snapshot'ları hesaplanır, saklanmaz).
- Analiz motoru bilinçli olarak saf Python'dır; `ARCHITECTURE.md`'deki pandas/NumPy/SciPy notundan sapma [D-007](DECISIONS.md#d-007-m2-teknik-analiz-motoru-yöntemleri) ile kayıtlıdır. Snapshot determinizmi `generated_at` dışında aynı girdide birebir aynıdır.
- M2 snapshot'ı yalnızca son bar değerlerini içerir ve değişmedi. M3 grafikleri için ayrı `chart-data` seri sözleşmesi [D-008](DECISIONS.md#d-008-m3-grafik-verisi-sözleşmesi-ve-frontend-grafik-mimarisi) ile tanımlandı; frontend hiçbir indikatör/S/R hesabı yapmaz.
- M3 manuel smoke testi kullanıcı DB'sine dokunmadan geçici bir SQLite dosyasında sentetik AAPL/MSFT `1d`+`1wk` barlarıyla yapıldı; üretim verisi veya mapping durumu değiştirilmedi.
- Sync eşzamanlılık kilidi yalnızca tek süreç içinde geçerlidir (localhost MVP için yeterli kabul edildi); çok süreçli dağıtımda süreçler arası koruma sağlamaz.
- Haftalık bar yeniden zamanlaması aynı haftanın günlük barlarıyla yapılır; günlük kapsamı eksikse sessizce yanlış tarih yazmak yerine provider verisi reddedilir.
- Yol haritasındaki watchlist CRUD uçları bu Provider & Sync diliminde uygulanmadı; ayrı görev olarak ele alınmalıdır.
- Windows sandbox ortamında Starlette `TestClient` (`anyio` socketpair) takılabildiği için `pytest` koşuları sandbox dışı veya normal yerel terminalde `0.12s` sürede tamamlanmaktadır.