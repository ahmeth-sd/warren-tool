# MarketScope AI - Geliştirme Yol Haritası (M0-M8)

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

---

## M6 – Çoklu Enstrüman, Provider-Native Timeframes ve Avrupa ETF Eşlemeleri ✅ Tamamlandı (M6.1/M6.2 dahil)
- **Amaç:** Çoklu enstrüman/timeframe desteği, provider-native barlar, doğrulanmış Avrupa ETF Yahoo eşlemeleri ve seans takvimine dayalı bar tamamlanması.
- **Kapsam ve Görevler:**
  - M6: 12 provider-native timeframe, `bar_timestamp` PK'sı, timeframe başına sync state, grafik/snapshot ayrımı — [D-015](DECISIONS.md#d-015-m6-çoklu-enstrüman-ve-provider-native-timeframe-desteği).
  - M6.1: `VWRA.L/VUAA.L/CSPX.L/VWCE.DE` metadata doğrulaması, explicit provider mapping seed'i, doğrulanmış mapping koruması, yalnız doğrulanmış ETF'ler için `1h/1d/1wk` ilk sync — [D-017](DECISIONS.md#d-017-m61-avrupa-etf-yahoo-mapping-doğrulaması-ve-ilk-senkronizasyon).
  - M6.2: Exchange seans takvimi, tatil/hafta sonu/DST kuralları, 30 dk grace period, bilinmeyen exchange fallback'i ve sınırlı malformed OHLCV atlama politikası — [D-018](DECISIONS.md#d-018-seans-takvimi-tabanlı-günlük-tamamlanma-grace-period-ve-veri-kalitesi).
- **Kabul Kriterleri:** Doğrulanmamış mapping sync'e açılmaz; günlük bar kapanış + grace sonrası tamamlanır; grafik/analiz/AI tamamlanmamış bar davranışı backend ile tutarlıdır; test/lint/build temizdir.
- **Test Gereksinimleri:** Mapping/seed/sync, seans/tatil/DST/grace, `1h`/`90m` son bar, bilinmeyen exchange fallback, snapshot/Gemini tamamlanmış bar kapsamı ve korunan `1wk/1mo/3mo` davranışı.

---

## M4.1 – Çok Vadeli, Yatırımcı Odaklı AI Teknik Raporlar ✅ Tamamlandı
- **Amaç:** M4 raporlarını yalnızca gösterge listeleyen v1 yapısından, günlük (`1d`) ve haftalık (`1wk`) doğrulanmış snapshot'ları ayrı ayrı kullanan, karar destekleyici Türkçe teknik analiz raporuna dönüştürmek; eski raporları ve reuse/arşiv davranışını korumak.
- **Kapsam ve Görevler:**
  - Günlük + haftalık çift snapshot'lı `2.0.0` girdi payload'ı (`daily_analysis`, `weekly_analysis`, `instrument_metadata`, `data_freshness`, `analysis_context`), backend hesaplı destek/direnç uzaklıkları, SMA/EMA uzaklıkları, MACD histogram yönü, RSI bölgesi, trend sınıflandırma girdileri ve veri boşluğu/stale uyarıları — [D-019](DECISIONS.md#d-019-m41-çok-vadeli-yatırımcı-odaklı-ai-rapor-mimarisi).
  - Yönetici özeti, kısa/orta/uzun vade görünümü, gösterge yorumları, destek/direnç, üç senaryo, izleme listesi (en fazla 5) ve veri kalitesi/sınırlamalar bölümlerinden oluşan yapılandırılmış şema ve anlamsal doğrulama.
  - Prompt/şema/pack sürümleme, hash/reuse uyumu, eski `1.0.0` raporların okunabilirliği ve frontend v2 rapor paneli (vade/senaryo kartları, yüzde uzaklıklar, tarih ve veri kalitesi uyarıları, eski rapor görünümü).
  - Gerçek AAPL kabul testi: günlük ve haftalık verinin birlikte kullanıldığı, kısa vadeli zayıflığın haftalık trendden ayrıldığı, senaryoların gerçek seviyelerle anlamlı farklılaştığı ve uydurma hacim/hedef içermediği doğrulanır.
- **Kabul Kriterleri:** Backend unit/API testleri ve frontend testleri yeşil; eski v1 raporlar açılabilir; aynı girdide reuse, değişen snapshot/sürüm/modelde yeni hash; gerçek rapor çıktısı tüm doğrulamalardan geçer; lint/typecheck/build temiz.
- **Test Gereksinimleri:** Günlük+haftalık birleşik payload/rapor, yetersiz haftalık veri, stale/eksik bar dışlama, destek/direnç ve SMA uzaklıkları, senaryo seviye tutarlılığı, uydurma değer reddi, şema doğrulaması, cache hash değişimi, eski rapor okunabilirliği ve reuse testleri (mock/fake provider ile).

---

## M8 – Portföy Yönetimi (Çok Para Birimli İşlem Defteri) ✅ Tamamlandı
- **Amaç:** İşlem defterine dayalı çok para birimli portföy takibi; hesaplar, işlemler, ağırlıklı ortalama maliyet, fiyat/kur ayrıştırmalı gerçekleşmiş/gerçekleşmemiş K/Z, manuel varlıklar ve eksik veriyi tahmin etmeyen değerleme.
- **Kapsam ve Görevler:**
  - `0005_portfolio_ledger` eklemeli migration'ı (`portfolio_accounts`, `portfolio_transactions`, `manual_assets`, `manual_asset_valuations`, `fx_rates`; `ScaledDecimal` BigInteger depolama; FK/CHECK/index; geçici DB'de tur testi; kullanıcı DB'sine uygulanmadı) — [D-021](DECISIONS.md#d-021-m8-portföy-defteri-ağırlıklı-ortalama-maliyet-ve-çok-para-birimli-değerleme-mimarisi).
  - Backend servis/hesaplayıcı: `BUY/SELL/DEPOSIT/WITHDRAWAL/FEE/DIVIDEND/TRANSFER`, pozitif miktar/fiyat, SELL≤pozisyon, para birimi/hesap tutarlılığı, geçmiş tarihli işlemlerde kronolojik yeniden oynatma, düzenleme/silmede yeniden doğrulama, SHA-256 parmak izi + `allow_duplicate` onayı, transfer net-sıfır; alış ücreti maliyete eklenir, fiyat/kur etkisi ayrı; işlem anı kuru değişmez; eksik kur/fiyat `null` + uyarı.
  - Manuel varlıklar: kullanıcı tanımlı varlık, salt-eklemeli değerleme geçmişi (`source=manual`), piyasa verisine zorlanmaz.
  - API: `/api/portfolio` özet + hesap/işlem/manuel varlık/değerleme/kur uçları, kur yenileme; Pydantic `DecimalJSON` taşıması.
  - Frontend: `/portfolio` ayrı sayfası ve gezinme; özet kartları, varlık/para birimi dağılım çubukları, pozisyon tablosu, hesap yönetimi, işlem ekleme/düzenleme/silme + geçmiş, manuel varlık/değerleme yönetimi, kur yönetimi; Türkçe yükleme/boş/eksik veri/hata durumları; `tr-TR` tutar/yüzde formatı ve K/Z renk ayrımı.
- **Kabul Kriterleri:** Backend `ruff check`/`ruff format --check` ve `pytest` (420 test) yeşil; frontend `typecheck`/`lint`/`vitest` (79 test)/`build` yeşil; kullanıcı DB'si ve `.env` değişmemiş; migration yalnız geçici DB'de doğrulanmış.
- **Test Gereksinimleri:** Hesaplayıcı birim testleri (ağırlıklı ortalama maliyet, kısmi satış, fiyat/kur ayrımı, transfer net-sıfır, geçmiş tarihli işlem, eksik fiyat/kur, manuel değerleme), API entegrasyon testleri (CRUD, doğrulamalar, mükerrer/`allow_duplicate`, silme sonrası yeniden doğrulama, kur yenileme), migration tur testi ve frontend yükleme/boş/CRUD/pozisyon tablosu/hata/format testleri.

---

## M8.2 – Raporlama Para Birimi ve Veri Kalitesi Entegrasyonu ✅ Tamamlandı
- **Amaç:** M8/M8.1 portföy defteri üzerinde TRY/USD/EUR raporlama para birimi, tarihsel maliyet korumalı fiyat/kur etkisi ayrıştırması, ayrıntılı veri kalitesi uyarıları ve frontend entegrasyonunu tamamlamak; mevcut API davranışını ve IBKR import sözleşmesini korumak.
- **Kapsam ve Görevler:**
  - `calculate_ledger` raporlama para birimi izi (`cost_basis_reporting`, `avg_cost_reporting`, gerçekleşmiş raporlama K/Z, fiyat/kur etkileri); `FxTable.rate_at` ile tarihsel doğrudan/ters/çapraz kur ve `resolve` ile kullanılan saklı FX çifti izleme — [D-023](DECISIONS.md#d-023-m82-raporlama-para-birimi-tryusdeur-ve-tarihsel-maliyet-entegrasyonu), [D-024](DECISIONS.md#d-024-m82-denetim-düzeltmeleri--veri-tazeliği-ayrıntılı-fx-uyarıları-üçlü-kur-ve-yuvarlama-politikası).
  - `build_portfolio_overview(session, display_currency, reporting_currency=None)` ve `GET /api/portfolio`: `reporting_currency` (varsayılan TRY) + legacy `display_currency`; eski `_display` alanları korunurken `_reporting` alanları, `return_pct_reporting`, `cash_balances`, `used_fx_rates`, `warning_details` ve ayrıştırılmış uyarı/sayaçlar.
  - Veri kalitesi: `missing_historical_fx` / `missing_current_fx` ayrımı (legacy `missing_fx` korunur), eksik kur çifti/tarih detayı; `PORTFOLIO_STALE_AFTER_DAYS = 5` ile `stale_fx`/`stale_price`; eski veri güncelmiş gibi gösterilmez.
  - Üçlü para birimi: doğrudan tarihsel varlık→raporlama kuru yoksa işlemdeki `tx.fx_rate` (hesap/varlık) × tarihsel hesap→raporlama kuru ile kesin çapraz; iki gerçek kur yoksa `None`.
  - Yuvarlama: 8 ondalık API çıktısında `unrealized = mv−cost`, `fx_effect = unrealized−price_effect`, `realized_fx = realized_pnl−realized_price` residual politikasıyla eşitlikler tam korunur.
  - Frontend: raporlama para birimi seçici (TRY varsayılan/USD/EUR), “Gerçekleşmemiş Pozisyon Getirisi” etiketi, kullanılan FX kurları kartı (çift bazlı tarih/eski veri), pozisyon bazlı fiyat tarihi, eksik/eski FX uyarıları; fiyat/kur etkisi açılabilir `Detay` alanında.
  - Denetim incelemesi: IBKR CSV'de timezone metadata'sı olmadığı doğrulandı, parser duvar saatini dönüştürmeden koruyor; eksik tarihsel FX sonrası `realized_*_reporting=None` kalıcı değil, kur eklenince sonraki istekte yeniden hesaplanıyor.
- **Kapsam/kabul sapmaları:** İlk M8.2 taslağındaki global `latest_fx_date`/`latest_price_date` alanları denetim sonrası kaldırıldı; yerine `used_fx_rates` + pozisyon bazlı `price_date` getirildi. 5 günlük staleness eşiği, ayrıştırılmış FX uyarı kodları/detayları ve üçlü para birimi çapraz fallback'i denetim düzeltmesi olarak kapsama eklendi. `missing_fx` geriye dönük uyumluluk için korunuyor. Legacy `_display` maliyet semantiği değiştirilmedi.
- **Kabul Kriterleri:** Backend `ruff check app tests`/`ruff format --check app tests` ve `pytest` (444 passed, 1 skipped; gerçek IBKR CSV testi env ile 1 passed) yeşil; frontend `typecheck`/`lint`/`vitest` (82 test)/`build` yeşil; eşitlikler TRY/USD/EUR, çoklu alım/kısmi satış, ters kur, üçlü para birimi ve eksik/eski FX senaryolarında doğrulanmış; gerçek kullanıcı DB'si değişmemiş; migration/seed/import çalıştırılmamış; commit/push yapılmamıştır.
- **Test Gereksinimleri:** Hesaplayıcı birim testleri (WAC, kısmi satış, tarihsel raporlama maliyeti, fiyat/kur etkisi, üçlü kur, ters kur/yuvarlama, eksik FX, manuel varlık), API entegrasyon testleri (raporlama para birimleri, eski/yeni FX tarihleri, stale fiyat/kur, ayrıntılı uyarılar, nakit işlemlerinin performansı etkilememesi, kendi kendini onaran gerçekleşmiş K/Z), IBKR import/gerçek CSV kabul testi ve frontend raporlama/tarih/uyarı testleri.

---

## M7 – Watchlist ve Yatırımcı Paneli ✅ Tamamlandı
- **Amaç:** Tek enstrümanlık grafik çalışma alanını, tüm izleme listesini tek toplu istekle yatırımcı bakışıyla sunan, güvenli senkronizasyon ve manuel AI raporu erişimi sağlayan bir panele dönüştürmek; mevcut M1–M6/M4.1 sözleşmelerini korumak.
- **Kapsam ve Görevler:**
  - Watchlist CRUD API'si (`GET/POST /api/watchlist`, `DELETE /api/watchlist/{instrument_id}`, atomik `PATCH /api/watchlist/reorder`, `GET /api/watchlist/search?q=`); mükerrer ekleme engeli, veri silmeyen çıkarma — [D-020](DECISIONS.md#d-020-m7-watchlist-ve-yatırımcı-paneli-mimarisi).
  - Tek toplu `GET /api/dashboard` ucu: sabit sorgu sayısı (N+1 yok), günlük/haftalık M6 tamamlanmış bar snapshot'ları, backend trend/tazelik sınıflandırması, v1/v2 AI rapor metaları, provider/Gemini çağrısı yok.
  - `POST /api/dashboard/sync` ile sıralı, ID tekilleştiren, enstrüman başına hatayı izole eden toplu senkronizasyon; mevcut tek enstrüman sync ucu korunur.
  - Frontend: `/` Yatırımcı Paneli (özet, aranabilir/filtrelenebilir/sıralanabilir tablo, ekleme/kaldırma/sıralama, tek/toplu sync, manuel AI raporu), `/instrument/:id` mevcut grafik çalışma alanı (M6 12 timeframe korunur), Türkçe yükleme/boş/hata/kısmi hata durumları.
- **Kabul Kriterleri:** Watchlist'ten çıkarma enstrüman/OHLCV verisini silmez; dashboard açılışı sağlayıcı veya AI çağrısı yapmaz; toplu sync kısmi hatada diğer enstrümanları tamamlar; frontend'de indikatör hesabı yapılmaz; backend/frontend test, lint, tip ve build kontrolleri yeşildir.
- **Test Gereksinimleri:** Watchlist CRUD/kenar durumları, dashboard sorgu sayısı/trend/tazelik/v1-v2 rapor/kısmi hata, toplu sync başarı ve izolasyon, frontend panel özet/tablo/arama/filtre/sıralama/ekleme-kaldırma/sync/AI raporu/rota testleri.
