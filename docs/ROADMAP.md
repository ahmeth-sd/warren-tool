# MarketScope AI — Geliştirme Yol Haritası (M0–M5)

Her milestone kendi içinde test edilebilir ve bağımsızdır. Kullanıcı onayı olmadan bir sonraki milestone'a geçilmez.

---

## M0 – Foundation
- **Amaç:** Sağlam monorepo iskeleti, yapılandırma, SQLite bağlantısı, temel API, test/lint altyapısı ve Git düzenini kurmak.
- **Bağımlılıklar:** Yok.
- **Kapsam ve Görevler:**
  - Git deposu başlatma (`git init`), `.gitignore`, `.env.example`, kök `README.md`.
  - `backend/`: `uv` + `pyproject.toml`, FastAPI iskeleti, `pydantic-settings` config (`SecretStr`), maskeli logging, SQLite WAL oturumu + Alembic temel kurulumu, `/api/health`.
  - `frontend/`: Vite + React + TypeScript + Tailwind + Vitest temel kurulumu ve backend proxy.
  - `ruff`, `pytest`, `tsc --noEmit`, `vitest` çalışma doğrulaması.
- **Kabul Kriterleri:**
  - `/api/health` HTTP 200 döner ve SQLite bağlantısını doğrular.
  - `.env` örnek şablonu mevcuttur; gizli anahtarlar `.gitignore` ile korunur.
  - `ruff check`, `pytest`, `tsc --noEmit` ve `vitest` sıfır hatayla geçer.
- **Test Gereksinimleri:** Sağlık endpoint'i testi, config yükleme/maskeleme testi, frontend smoke testi.

---

## M1 – Market Data
- **Amaç:** Çoklu borsa/para birimli enstrüman modelini, `yfinance` adaptörünü, veri doğrulamasını, 6 saatlik cache mekanizmasını ve takip listesini kurmak.
- **Bağımlılıklar:** M0.
- **Kapsam ve Görevler:**
  - 6 çekirdek tablonun Alembic migrasyonu (`instruments`, `instrument_provider_mappings`, `watchlist_items`, `ohlcv_bars`, `sync_states`, `ai_reports`).
  - `MarketDataProvider` soyut arayüzü ve `YahooFinanceProvider` (`auto_adjust=False`, `Adj Close` ayrı).
  - Başlangıçtaki 10 enstrümanın metadata ve tarihsel veriyle doğrulanması (özellikle `VWCE` ve Avrupa ETF eşlemeleri — [D-005](DECISIONS.md#d-005-vwce-ve-enstrüman-sembol-eşlemesi)) ve split/dividend davranışının doğrulanması ([D-001](DECISIONS.md#d-001-fiyat-düzeltme-politikası-auto_adjustfalse)).
  - Watchlist CRUD, OHLCV artımlı senkronizasyon, OHLCV invariant doğrulaması, 6 saat TTL cache ve manuel yenileme endpoint'i.
- **Kabul Kriterleri:**
  - Doğrulanmamış sağlayıcı sembolü aktif senkronizasyona açılmaz.
  - Bozuk OHLCV barları reddedilir.
  - 6 saatlik TTL içinde ikinci istek sağlayıcıya çıkmaz; manuel yenileme taze veri çeker.
  - Aynı ticker farklı borsa/para biriminde çakışmaz.
- **Test Gereksinimleri:** `MockMarketDataProvider` ile TTL, incremental sync, geçersiz OHLCV reddi, çoklu borsa ayrımı ve API testleri.

---

## M2 – Technical Analysis Engine
- **Amaç:** Tamamen deterministik Python indikatör motoru, modüler destek/direnç tespiti ve AI'ya hazır kompakt analiz snapshot'ı üretmek.
- **Bağımlılıklar:** M1.
- **Kapsam ve Görevler:**
  - SMA, EMA, RSI, MACD, Bollinger Bands, ATR hesaplayıcıları (saf NumPy/Pandas).
  - Modüler `SupportResistanceDetector` (bölge bazlı destek/direnç seviyeleri).
  - Kompakt `TechnicalAnalysisSnapshot` JSON üreticisi (`~600–1200` token hedefli) ve `/api/instruments/{id}/analysis` endpoint'i.
- **Kabul Kriterleri:**
  - Hesaplamalar yalnızca backend OHLC serisi üzerinden deterministik çalışır (`Adj Close` ile karıştırılmaz).
  - Eksik/kısa veri serisinde çökme olmaz (`null` + uyarı).
  - Snapshot tüm kaynak metadata'sını (sağlayıcı, tarih, gecikme, para birimi) taşır.
- **Test Gereksinimleri:** Bilinen matematiksel sentetik seriler ve golden fixture'lar üzerinde birim testleri (`pytest`), kenar durumları (yetersiz bar, sıfır hacim).

---

## M3 – Frontend Dashboard
- **Amaç:** Türkçe kullanıcı arayüzü, takip listesi ve TradingView Lightweight Charts 5.x ile interaktif teknik analiz ekranlarını oluşturmak.
- **Bağımlılıklar:** M1 ve M2. *(Kodlamadan önce LWC 5.x API'si Context7 ile doğrulanır.)*
- **Kabul ve Görevler:**
  - Dashboard ve enstrüman detay görünümü (takip listesi, sembol arama/ekleme, borsa & para birimi rozetleri).
  - Lightweight Charts 5.x mum grafiği, hacim, SMA/EMA/BB katmanları, destek/direnç seviyeleri, RSI/MACD/ATR panelleri.
  - `1d` / `1wk` ve tarih aralığı seçimi, manuel veri yenileme butonu, backend'den gelen teknik özet kartları.
  - Loading, empty ve hata durumları (Türkçe mesajlar).
- **Kabul Kriterleri:**
  - Frontend'de hiçbir indikatör veya D/D hesabı yapılmaz; tüm değerler API'den gelir.
  - `1d`/`1wk` geçişleri ve indikatör aç/kapa kontrolleri tutarlı çalışır.
  - `tsc --noEmit` ve `vitest` yeşil geçer.
- **Test Gereksinimleri:** API hook mock'ları ile bileşen testleri (boş durum, hata durumu, seri toggle, enstrüman seçimi).

---

## M4 – Gemini Reports ✅ Tamamlandı
- **Amaç:** Manuel tetiklemeli, yapılandırılmış ve doğrulanmış Türkçe Gemini araştırma raporları ve rapor arşivi oluşturmak.
- **Bağımlılıklar:** M2 ve M3. *(Kodlamadan önce `google-genai` SDK ve güncel model seçenekleri Context7 ile doğrulanır.)*
- **Kapsam ve Görevler:**
  - `LLMProvider` arayüzü, `GeminiProvider` (`google-genai`), `MockLLMProvider`.
  - Yapılandırılmış prompt şablonu (sıfır hesaplama, sıfır uydurma, yatırım tavsiyesi değildir).
  - Backend çıktı doğrulaması (şema + kaynak metadata/fiyat tutarlılık kontrolü) ve `ai_reports` kaydı.
  - Frontend AI Rapor paneli, manuel üretme butonu, rapor arşivi ekranı ve API tüketim korumaları (mevcut raporu yeniden kullanma seçeneği).
- **Kabul Kriterleri:**
  - Veri senkronizasyonu asla otomatik AI çağrısı tetiklemez.
  - Gemini yalnızca kompakt snapshot JSON'unu alır; ham OHLCV gönderilmez.
  - Model adı kodda sabitlenmez, `.env` üzerinden okunur.
  - Geçmiş raporlar tekrar açılabilir ve üretildiği snapshot ile ilişkilidir.
- **Test Gereksinimleri:** `MockLLMProvider` ile payload boyutu/içeriği testi, geçersiz AI çıktısı reddi, arşiv CRUD testleri, frontend rapor paneli testi.

---

## M5 – QA & Release ✅ Tamamlandı
- **Amaç:** Uçtan uca güvenilirlik, veri tutarlılığı, yedekleme, güvenlik denetimi ve yerel kurulum dokümantasyonunu tamamlamak.
- **Bağımlılıklar:** M0–M4.
- **Kapsam ve Görevler:**
  - Uçtan uca entegrasyon testleri ve hata senaryoları (sağlayıcı kesintisi, rate-limit, eksik API key).
  - Veri tutarlılığı ve split senaryosu kontrolleri.
  - SQLite Online Backup (`sqlite3.Connection.backup()`) aracı/endpoint'i ve bütünlük testi.
  - API key güvenlik/log maskeleme denetimi.
  - Kullanılabilirlik cilaları, `README.md` ve yerel çalıştırma kılavuzu.
- **Kabul Kriterleri:**
  - Tüm backend ve frontend testleri + lint/tip kontrolleri yeşil geçer.
  - Yedeklenen SQLite dosyası `PRAGMA integrity_check` = `ok` verir.
  - Uygulama tek kullanıcı yerel ortamda sıfırdan dokümandaki adımlarla ayağa kalkar.
- **Test Gereksinimleri:** Tam regresyon paketi, yedekleme/geri yükleme doğrulama testi, API key maskeleme testi.
