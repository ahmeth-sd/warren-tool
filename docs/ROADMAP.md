# MarketScope AI - Geliştirme Yol Haritası (M0-M9)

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

---

## M9 – Yatırımcı Profili, Karar Günlüğü ve Portföy Bağlamlı AI Değerlendirmesi

### M9.1 – Yatırımcı Profili ve Karar Günlüğü (AI'siz) ✅ Tamamlandı (`0006_investor_memory` kullanıcı DB'sine uygulanmadı; commit `f306e96`)
- **Amaç:** Kullanıcının yatırımcı profilini ve istediği yatırım kararlarının gerekçe ve beklentilerini sürümlü, düzenlenebilir ve şeffaf bir yerel hafızada tutmak; kullanıcıyı zorunlu form yüküne sokmadan yalnızca anlamlı bağlamlarda `/investor` sayfasında tek bir kısa soru önermek.
- **Kapsam ve Görevler:**
  - Eklemeli `0006_investor_memory` migration'ı: `investor_profile_revisions`, `decision_entries`, `decision_revisions`, `investor_settings`, `prompt_dismissals`; `decision_entries` için kapalı kararın yeniden açılmasını engelleyen SQLite trigger (`trg_decision_entries_no_reopen`). M8 tabloları ve `ai_reports` değiştirilmez; gerçek DB'ye uygulama yedek + `PRAGMA integrity_check` + açık onay gerektirir; downgrade yalnız disposable test DB'sinde test edilir.
  - Profil yalnızca 5 alan: `risk_tolerance` (`low/moderate/high`), `investment_horizon` (`short/medium/long`), `liquidity_need` (`low/medium/high`), `objectives` (≤500, opsiyonel), `constraints` (≤500, opsiyonel). Her kayıt/güncelleme yeni, değiştirilemez revizyon üretir (güncel profil = en yüksek `version_no`); kaynak `manual_edit` veya `self_assessment`; otomatik/periyodik hatırlatma yok.
  - Opsiyonel karar günlüğü: enstrüman, manuel varlık veya portföy düzeyi; `review_date` opsiyonel; `thesis` zorunlu, `expectation` opsiyonel. Her değişiklik `initial`/`updated`/`view_changed`/`closed` revizyonu + değişiklik nedeniyle saklanır; eski görüş korunur; kapalı karar serviste 409 ve DB trigger'ı ile yeniden açılamaz; durum güncellemesi ve revizyon aynı transaction'dadır.
  - Hedef bazlı deterministik bağlamsal sorular (LLM'siz, tek `compute_condition_fingerprint` yardımcısıyla canonical JSON + SHA-256): (1) açık karar kaydı olmayan yeni pozisyon için gerekçe önerisi (`instrument:{id}` / `manual_asset:{id}`), (2) `review_date` gelen açık karar için görüş güncelleme sorusu (`decision:{id}`). Tek seferde en fazla bir soru (`decision_review_due` öncelikli); "Şimdi değil" 7 gün erteler (`snoozed` + `snoozed_until`), "Gerek yok" koşul parmak izi değişene kadar gizler (`dismissed`); bayat fingerprint 409; kullanıcı tercihlerden tüm soruları kapatabilir. Sorular yalnızca `/investor` sayfasında gösterilir.
  - API (`/api/investor`): `GET/PUT /profile`, `GET /profile/revisions`, `GET/POST /decisions`, `GET/PATCH /decisions/{id}`, `POST /decisions/{id}/close`, `GET /prompts`, `POST /prompts/snooze`, `POST /prompts/dismiss`, `GET/PUT /preferences`. Profil/karar/prompt işlemleri sağlayıcı, market-data veya AI çağrısı yapmaz.
  - Frontend: `/investor` rotası ve "Yatırımcı" gezinmesi; profil kartı + manuel düzenleme / kısa öz-değerlendirme + revizyon geçmişi; karar günlüğü listesi/ekleme/güncelleme/kapatma/revizyon geçmişi; tek bağlamsal soru kartı; soruları kapatma anahtarı; `/portfolio` yalnızca bağlantı sunar; Türkçe yükleme/boş/hata durumları.
- **Kapsam Dışı:** AI çağrıları (M9.2), otomatik bildirim/zamanlayıcı, M8 defter/import/K-Z değişikliği, M4.1 rapor değişikliği, çok kullanıcı, yatırım tavsiyesi/skorlama.
- **Kabul Kriterleri:** Profil 5 alanlıdır ve her güncelleme eski revizyonları korur; karar güncellemelerinde eski gerekçe/beklenti ve değişim nedeni görünür; kapalı karar 409 döner, SQLite trigger doğrudan `closed→open` güncellemesini engeller, kapatma revizyonu ve durum güncellemesi aynı transaction'da başarısız olursa ikisi de geri alınır; karar kaydı olmaması M8 işlem/portföy API'lerini etkilemez; bağlamsal sorular deterministik, hedef bazlı, en fazla bir aktif, 7 gün erteleme ve koşul değişene kadar reddetme davranışlarını uygular, bayat fingerprint 409 döner, ayarlardan kapatılabilir; profil/karar işlemleri provider/AI çağrısı yapmaz; migration disposable DB'de `0005→0006→0005→0006` turunu M8 verisini koruyarak tamamlar; backend `ruff check`/`format --check` + `pytest` yeşil; frontend `typecheck`/`lint`/`vitest`/`build` yeşil; kullanıcı DB'si ve `.env` değişmemiş; commit/push yok.
- **Test Gereksinimleri:** `tests/test_investor_api.py` (profil revizyonları, karar CRUD/revizyon/kapatma/portföy düzeyi, DB trigger, atomik kapatma rollback'i, prompt erteleme/expiry/reddetme/fingerprint izolasyonu/öncelik/tercih, sıfır provider/AI çağrısı), `tests/test_migrations.py` (`0005→0006→0005→0006` turu + trigger varlığı), frontend `InvestorPage.test.tsx` (boş durum, profil manuel/öz-değerlendirme + geçmiş, prompt ertele/reddet, tercih, karar ekleme/güncelleme/geçmiş/kapatma) ve `App.test.tsx` (`/investor` rotası ve `/portfolio` bağlantısı).

### M9.2 – Portföy ve Yatırımcı Profili Bağlamlı AI Değerlendirmesi ✅ Tamamlandı (commit bekliyor; `0007_portfolio_reviews` kullanıcı DB'sine uygulanmadı)
- **Amaç:** Kullanıcının her istekte açıkça onayladığı minimize edilmiş portföy, profil ve seçili karar bağlamını yorumlayan, tavsiye vermeyen, veri kısıtlarını belirten yeni ve ayrı bir AI değerlendirmesi üretmek; M4.1 teknik rapor sözleşmesini ve M8'i korumak.
- **Planlanan Kapsam ve Görevler:**
  - Eklemeli `0007_portfolio_reviews` migration'ı: `portfolio_review_reports` (onaylı tam payload `input_snapshot_json`, `consent_confirmed_at` sunucu UTC, `payload_hash`, `included_optional_fields`, `include_absolute_amounts`); `DELETE /api/portfolio/reviews/{id}` kaydı/payload'ı/raporu kalıcı siler; mevcut `ai_reports` ve M8 tabloları değişmez.
  - Gizlilik akışı: `POST /api/portfolio/reviews/preview` provider çağırmadan canonical JSON'dan deterministik `payload_hash` + tam payload + dahil/hariç alan listesi döner. Varsayılan payload yalnız dağılım oranları/getiri yüzdeleri + yapılandırılmış profil enum'ları + yapılandırılmış açık karar özetidir; mutlak tutarlar (`include_absolute_amounts`) ve serbest metinler (`objectives`, `constraints`, `thesis`, `expectation`, `change_reason`) opt-in'dir; hesap/broker adları, işlem notları ve ham işlem defteri her zaman hariçtir; deterministik karar kırpma sınırı (25) preview'da görünür.
  - Üretim: `consent=true` + `payload_hash` zorunlu; sunucu payload'ı aynı seçimlerle yeniden oluşturur, hash uyuşmazlığında 409 döner ve provider çağrılmaz; onay zamanı sunucu tarafından UTC kaydedilir; provider'a giden JSON = onaylanan = arşivlenen JSON (birebir eşitlik testi). Yeni ayrı şema + anlamsal doğrulama (payload'da olmayan sayı, tavsiye, uygunluk skoru, hedef getiri yasağı); reuse `payload_hash + model + prompt + schema`, `force` bypass; tüm AI işlemleri `/investor` sayfasında, `/portfolio` yalnızca bağlantı verir.
- **Kapsam Dışı:** Otomatik AI tetikleme, AI'nın profili/kararı değiştirmesi, yatırım tavsiyesi, uygunluk puanı, temel analiz/makro/haber, M8 hesaplama değişikliği.
- **Kabul Kriterleri:** Preview provider çağırmaz ve deterministik hash döner; varsayılan payload'da mutlak tutar/serbest metin/hesap-broker-işlem detayı yoktur; seçimler hash'i değiştirir; onaysız veya bayat hash'li istek provider çağırmaz ve 422/409 döner; onay zamanı sunucudan gelir; onaylı üretimde provider payload'ı = arşivlenen payload; aynı girdide `200 + reused:true`, `force` yeni rapor; tavsiye/uydurma sayı içeren çıktı 502 ile reddedilir ve yazılmaz; `DELETE` sonrası kayıt reuse edilmez; M4.1/M8 API ve testleri değişmeden geçer; `0006→0007→0006` disposable DB turu geçer; backend/frontend test/lint/tip/build yeşil; kullanıcı DB'si ve `.env` değişmemiş; commit/push yok.
- **Test Gereksinimleri:** Payload minimizasyonu/gizlilik, seçim ve hash değişimi, onaysız/bayat hash reddi, sunucu onay zamanı, provider payload = arşiv eşitliği, reuse/force/arşiv/silme, şema/anlamsal doğrulama (mock provider), disposable migration turu, frontend önizleme/onay/arşiv/silme testleri; gerçek Gemini kabul testi yalnızca ayrı kullanıcı onayıyla.
- **Uygulama Notu (2026-12-21):** `portfolio_review_reports`, `/api/portfolio/reviews/*`, ayrı AI sözleşmesi (`1.0.0` / `m9.2-portfolio-review-v1`) ve `/investor` `PortfolioReviewPanel` ile tamamlandı. Kapsam ve kabul kriterlerinden sapma yok; ek olarak payload'da `payload_version`/`options` ve kodlu veri kalitesi sayaç/uyarıları bulunur, `provider_name` ve `schema_version` ayrı sütunlarda saklanır. Backend `pytest` **462 passed, 1 skipped**; `ruff check .` yalnız untracked `backend/inspect_db.py` için 3 mevcut bulgu verir (değişen dosyalar temiz); frontend `92 passed` + typecheck/lint/build temiz (ayrıntılar `docs/STATUS.md`).

## M10 – Otomatik Piyasa Senkronizasyonu, Portföy AI Onarımı ve Kripto Import Hazırlığı ✅ Tamamlandı (Stage 1/2/2.1/3/3.2; Stage 3.2 commit'leri `781e511`/`bd8d79d`/`2d12eaa`/`b92dad0` ile `origin/master`'a push edildi; `0008`/`0009`/`0010`/`0011` kullanıcı DB'sine uygulanmadı; tam 2017+ CSV kabulü beklemede)

### M10.1 – Otomatik fiyat senkronizasyonu ✅
- **Kapsam:** FastAPI lifespan'ine bağlı tek daemon `AutoSyncService` (`services/auto_sync.py`); `AUTO_SYNC_ENABLED` (varsayılan açık) ve `AUTO_SYNC_INTERVAL_SECONDS` (varsayılan 60, 1–3600). Ağır scheduler bağımlılığı yok. Aktif + doğrulanmış mapping'li enstrümanlarda mevcut `sync_states` timeframe'leri + `1d`/`1wk` mevcut `MarketDataSyncService` ile sıralı sync edilir; provider-native aralıklar/M6 kuralları korunur, 4h/resampling yok. Piyasa saati/bar tamamlanması/timeframe süresi ile gereksiz istek önlenir; `_sync_guard` çakışmayı engeller; hata izolasyonu, başarısız durumun görünür kalması ve eski barların korunması sağlanır; kapanışta görev durdurulur; manuel sync korunur. Mevcut sync-state/dashboard API'leri ve stale göstergeleri kullanılır; dashboard 60 sn'de bir yenilenir.
- **Test:** `tests/test_auto_sync.py` (ayarlar, piyasa saatleri, başlangıç+periyot, çakışma, hata izolasyonu/veri koruma, lifespan kapanışı/API).

### M10.2 – Portföy ve Profil AI değerlendirmesi ✅
- **Kök neden ve onarım:** Interactions API hatalarının public `google.genai.errors.APIError` dışındaki SDK hata ailesinden geldiği doğrulandı; HTTP 503 `InternalServerError` generic "ulaşılamadı" dalına düşüyordu. Sağlayıcı katmanı her iki hata ailesini yakalayıp güvenli kategorilere çevirir; rotalar 502/503/504/500 ayrımını güvenli detayla döndürür, loglara ham içerik yazılmaz, başarısız istek kaydedilmez. M9.2 doğrulaması prompt'un izin verdiği yuvarlamayı ve olumsuzlama cümlelerini kabul eder; prompt `m9.2-portfolio-review-v2` karakter sınırlarını belirtir; onay/hash/veri minimizasyonu akışı ve M4.1 raporları korunur. Gerçek kullanıcı portföy verisi dış servise gönderilmedi.
- **Test:** provider Interactions hata çevirisi + güvenli log; portföy API hata kategorileri (503/504/502/auth/rate/invalid output/config), başarısız istek kaydı yok, yuvarlama/olumsuzlama kabulü, mevcut M4.1 ve onay/hash/arşiv testleri. Backend `pytest` **476 passed, 1 skipped**; frontend `vitest` **94 passed**, typecheck/lint/build temiz. Ayrıntı [D-028](DECISIONS.md#d-028-m10-otomatik-piyasa-senkronizasyonu-ve-portföy-ai-hata-onarımı).

### M10 Stage 1 – Binance Transaction History parser + salt-okunur preview ✅
- **Kapsam:** `services/binance_import.py`, otomatik format algılama, 29 operation allowlist’i, satır/olay gruplama, coin mutabakatı ve salt-okunur `BinancePreviewRead`; ham `User ID`/cüzdan referansları modele alınmaz. `POST /import/preview` Binance/IBKR ayrımını yapar; `POST /import/commit` Binance için 422 salt-okunur döner. Gerçek 5.484 satırlık dosya parser/preview ile doğrulandı; CSV repoya eklenmedi.
- **Kabul/sapma:** Stage 1 kapsamı tamamlandı. Binance commit handler’ı kapsam dışı bırakıldı ve kapalı kaldı; bu Stage 3’e aittir. Ayrıntı [D-029](DECISIONS.md#d-029-m10-stage-1-binance-transaction-history-parser-ve-salt-okunur-preview-uygulandı).

### M10 Stage 2 – Kripto enstrüman, çift varlıklı defter ve audit şeması ✅
- **Kapsam:** `0008_crypto_ledger_audit` ile `asset_type='crypto'`, `OPENING_BALANCE`, `SWAP`, `REWARD`, `ASSET_TRANSFER_IN/OUT`, ikincil varlık/fee/`total_value`/`valuation_method`/`transfer_group_id` alanları, WAC/unknown-cost/realized P&L kuralları ve `import_batches`/`import_source_rows` audit tabloları eklendi. Migrate edilmemiş test DB’lerinde `0007→0008→0007→0008` turu ve downgrade guard’ı doğrulandı.
- **Kabul/sapma:** Muhasebe ve audit kapsamı tamamlandı; `0008` yalnız disposable DB’lerde doğrulandı, gerçek kullanıcı DB’sine uygulanmadı. Transfer semantiği Stage 2.1’de D-031 ile sıkılaştırıldı. Ayrıntı [D-030](DECISIONS.md#d-030-m10-stage-2-kripto-enstrüman-çift-varlıklı-defter-ve-içe-aktarma-denetim-şeması-uygulandı).

### M10 Stage 3.2 – Binance DI / Dual Savings pending audit ve kısmi import ✅ Tamamlandı (audit bulguları kapatıldı; `origin/master`'a push edildi; `0011` kullanıcı DB'sine uygulanmadı)
- **Audit kapanışı (D-034):** Keyfi Remark içeriği sabit maskeli etikete/fingerprint'e indirgenir; pending DI/DS exact/partial overlap ayrı audit ve karar akışıyla yönetilir; IBKR commit response eski 5 anahtarıyla sabitlenir; candidate match source_rows bütünlüğü doğrulanır; `0011` migration mevcut audit kayıtlarını koruma ve non-pending downgrade testiyle genişletilir. Backend `pytest` **579 passed, 3 skipped**, migration 20, env gerçek CSV 2 passed; frontend `vitest` **99 passed**, typecheck/lint/build temiz. Commit'ler `781e511`/`bd8d79d`/`2d12eaa`/`b92dad0`; `origin/master` HEAD `b92dad0`.
- **Kapsam/kabul sapmaları / sınırlar:** DI/Dual Savings ekonomik modeli ve hesap mapping'i bilinçli olarak ertelendi; D-033 kapsamında yalnız ledger dışı pending audit üretilir (principal/yield/REWARD/opening yok). `0011` gerçek kullanıcı DB'sine uygulanmadı, yalnız disposable SQLite'da doğrulandı. Eski 5.484 satırlık referans CSV oturumda bulunmadığından kabul mevcut 6.118 satırlık kök CSV ve türev commit testiyle sınırlıdır; tam 2017+ CSV nihai overlap/açılış/mutabakat kabulü beklemede.
- **Kapsam ve kabul:** `0011_pending_audit_candidates` migration'ı `import_batches.pending_count`, `import_source_rows.status` 64 karakter/`action='pending'` ve `import_candidate_matches` audit tablosunu ekler; downgrade pending veri/aday kaydı varken engellenir. `Dual Investment - Subscription/Settlement` ve `Dual Savings Settlement` satırları unsupported/commit-blocker olmaktan çıkarılıp `PENDING_REVIEW` ile pending audit'e alınır: 30 aday çevrim `CANDIDATE_PENDING_MODEL_AND_MAPPING_DECISION`, 3 belirsiz grup (BNB anomalisi, BUSD eşleşmemiş settlement + DS, BUSD açık subscription) `UNRESOLVED_DECISION`. Principal transferi, yield geliri, REWARD veya opening balance üretilmez; ham CSV `Account` ve diğer kaynak alanlar değiştirilmez; miktar farkı adjustment ile kapatılmaz; pending satırlar coin reconciliation ledger netinden hariç tutulur. Commit pending satırları `action='pending'`, statü etiketi ve `transaction_id=NULL` ile audit eder, aday eşleşmeleri aynı savepoint'te yazar, pending varsa batch `partial` olur; response pending_count/pending_source_rows/candidate_matches_count/batch_status döndürür. Aynı dosya hash'i partial batch dahil tekrar importu engeller; atomiklik/duplicate koruması ve IBKR davranışı korunur; reward değerleme ile Convert/Thirdparty/token kararları pending'den bağımsız uygulanır. Frontend ayrı pending audit tablosu/sayaçları ve doğrulanmış hareketlerden ayrımı gösterir. Backend `pytest` **579 passed, 3 skipped**, migration testleri 20, `ruff check app tests alembic` temiz; Frontend `vitest` **99 passed**, typecheck/lint/build temiz. Env-gated gerçek CSV testleri mevcut kök dosyayla 2 passed: 6.118 satır preview (unsupported=0, 96 pending satır, 30 aday + 3 belirsiz grup, 4.831 reward değerleme gereksinimi) ve gerçek 96 DI/DS + 1 Cash Voucher türev commit testi (1 REWARD + 96 pending audit + 33 aday eşleşme + partial batch). Gerçek kullanıcı DB'si `0007_portfolio_reviews` seviyesinde kaldı; kullanıcı DB'sine migration/import yapılmadı; Stage 3.2 commit'leri `781e511`/`bd8d79d`/`2d12eaa`/`b92dad0` ile `origin/master`'a push edildi. Ayrıntı [D-033](DECISIONS.md#d-033-m10-stage-32-binance-didual-savings-pending-audit-ve-kısmi-import-uygulandı).

### M10 Stage 3 – Binance atomik import, Small Asset Exchange, reward değerleme ve overlap audit ✅ Tamamlandı (commit'ler `62ad825`..`a73e827`; `origin/master`'a push edildi; `0010` kullanıcı DB'sine uygulanmadı)
- **Kapsam ve kabul:** `0010_small_asset_exchange` migration'ı ile `SMALL_ASSET_EXCHANGE` işlem türü (kaynak token + BNB çift varlık, `unit_price=1`, `fee=0`, bilinen `total_value`+`verified_price`/`manual_value` veya bilinmeyen `NULL` değer) ve `import_source_rows.action='already_imported'` eklendi; migration yalnız disposable SQLite'da `0007→0008→0009→0010→0009→0010`, CHECK redleri ve downgrade guard'larıyla doğrulandı. Small Asset bilinen değerde kaynak WAC üzerinden K/Z + BNB maliyeti, bilinmeyen değerde orantısal WAC azaltımı + K/Z `NULL` + BNB bilinmeyen maliyet (asla sıfır değil); iki kaynak satır aynı işleme audit edilir. Her REWARD kaynak satırı ayrı işlem/olaydır; saklı tamamlanmış 1d OHLCV kapanışı varsa `verified_price`, yoksa `needs_valuation`/açık kullanıcı değerlemesi (otomatik `zero_cost` yok); Referral Commission ayrı REWARD/fee netleştirmesi yok. Dual Savings `UNCERTAIN_REWARD` kalır (otomatik REWARD değil); Thirdparty onaylı dış transfer (giriş maliyet `NULL`); token migration `TOKEN_MIGRATION_OUT/IN` maliyet taşıma; BUSD→FDUSD/çok bacaklı Convert açık karar/eşleştirme/USD değerlemesi (1:1 yok); aynı/farklı varlık trade fee'leri doğru işlenir; kripto enstrümanları yalnız gerekli coinler için `CRYPTO/crypto/USD/UTC` oluşturulur/yeniden kullanılır. `services/binance_commit.py` salt-okunur bağlam toplar; `binance_import.build_binance_plan` deterministik plan/preview + `plan_hash` üretir; preview/commit aynı builder'ı kullanır, commit `file_hash`+`plan_hash`'i yeniden doğrular. Aynı broker+dosya hash'i tekrar importu engeller; farklı dosyalarda satır aday anahtarı (içerik + sıra numarası) ile tam çakışanlar `already_imported` audit edilir, meşru tekrarlar korunur, kısmi/çelişkili olay çakışması açık `skip` kararı olmadan commit'i engeller. Commit işlemler + kripto enstrümanları + batch + %100 gizlilik-güvenli kaynak satır audit'ini caller-owned transaction içindeki savepoint'te atomik yazar; hata tümünü geri alır. IBKR davranışı korunur. API/TS/UI additive plan/karar/değerleme/overlap/audit alanlarıyla güncellendi; `BinanceImportPreview` karar seçicileri, çok bacaklı Convert eşleştirme, ödül değerleme grupları, opsiyonel Small Asset değeri ve onaylı commit akışını içerir. Backend `pytest` **572 passed, 2 skipped**, migration testleri 19, yeni `test_binance_stage3.py` 19 test; `ruff check app tests alembic` temiz (`ruff check .` yalnız untracked `inspect_db.py`); frontend `vitest` **99 passed** (12 dosya), typecheck/lint/build temiz. Gerçek CSV env testi mevcut kök dosyayla geçti (64 desteklenmeyen Dual Investment satırı commit'i engelliyor); eski 5.484 satırlık referans dosyası bu oturumda bulunmadı/değiştirilmedi. Gerçek 2017+ tam CSV nihai overlap/açılış/mutabakat kabulü ve açık kullanıcı kararları beklemede; kullanıcı DB'sine migration/yazma yapılmadı. Ayrıntı [D-032](DECISIONS.md#d-032-m10-stage-3-binance-atomic-import-small-asset-exchange-ve-overlap-audit-uygulandı).

### M10 Stage 2.1 – İşlem güvenliği, transfer semantiği, toplu import ve reward görünürlüğü ✅
- **Kapsam ve kabul:** K1 genel PUT/DELETE’i legacy-editable türlerle sınırlar, `TRANSFER`/gelişmiş/K3 kayıtlarını salt okunur yapar ve fail-closed alan guard’ı uygular. K3 `0009_transfer_semantics` ile iç transferi (`ASSET_TRANSFER_*`, farklı hesaplar/aynı varlık-miktar), dış transferi (`EXTERNAL_TRANSFER_*`, tek taraflı known/zero/unknown maliyet) ve token migration’ı (`TOKEN_MIGRATION_*`, aynı hesap, toplam maliyet transferi + hedef WAC birleşimi) ayırır; `0009` guard ve `0007→0008→0009→0008→0009` disposable turu geçer. K2 `services/portfolio_bulk.py` tek doğrulama/replay, set-tabanlı duplicate, caller-owned transaction ve atomik audit yazımı sağlar; `services/import_adapters.py` minimal IBKR/Binance registry’sidir, IBKR fingerprint/response/audit sözleşmesi korunur ve Binance commit 422 salt-okunur kalır. K4 reward income’ı pozisyon/hesap/portföy API ve UI’sına ayrı metrik olarak taşır; kapalı pozisyon geçmişi korunur, sıfır `0`, eksik FX `null` ve uyarılıdır; nakit/piyasa değeri/K-Z/getiriye dahil edilmez.
- **Kabul/sapma:** K1–K4 kabul kriterleri disposable DB ve izole testlerle karşılandı. Gerçek kullanıcı DB’si `0008`/`0009` migration’ı ve gerçek Binance CSV commit/import’u kapsam dışı bırakılarak açık bırakıldı; Stage 3 başlatılmadı. K3’ün yeni endpoint semantiği D-030’daki genel `ASSET_TRANSFER` çiftini bilinçli olarak sıkılaştırdı (D-031). Doküman ve kod kapsamı `ab36b93`, `6994e28`, `1030f87`, `0630e46` commit’leriyle push edildi.
- **Doğrulama:** Backend `pytest` **547 passed, 2 skipped**; migration testleri 17 (disposable SQLite); `ruff check app tests alembic` ve format temiz. Frontend `vitest` **99 passed** (12 dosya), `tsc --noEmit`/lint/build temiz. Sentetik 5.484 adaylık bulk doğrulama tek replay/3 toplu flush/tek commit ile ~1,74 sn (tracemalloc kapalı) ölçüldü; tracemalloc açık tepe ~57,4 MB. Ayrıntı [D-031](DECISIONS.md#d-031-m10-stage-21-işlem-güvenliği-transfer-semantiği-toplu-import-ve-reward-görünürlüğü-uygulandı).

### M10.1 – Binance Ledger Integrity Remediation ✅ Tamamlandı
- **Kapsam:** H1-H3 import idempotency ve partial overlap/verified external duplicate korumaları; H4 pending quantity görünürlüğü (doğrulanmış quantity + ayrı pending quantity, maliyet/K-Z'ye dahil etmeden); H5 `1 USDT = 1 USD` sabit muhasebe varsayımının `PEG_ASSUMPTION` yöntem koduyla açık kaydı ve 15 mevcut işleme backfill'i; M2 bilinen kısmi portföy değeri ile toplam değerin ayrılması; L1 netleştirilmiş işlem ücretlerinin `fee_audit_json` ile audit izi; M1 UTC+3 duvar saati politikasının korunması ve fiyat sağlayıcısı için saat dilimi tasarım notu; H6 fiyat sağlayıcısı araştırması (uygulama sonraki aşamada).
- **Migration/veri:** `0012_binance_ledger_integrity` (`settlement_conversion_method`, `fee_audit_json`), `0013_fee_audit_instrument_ids` ve düzeltici `0014_restrict_peg_assumption` Online Backup API yedekleri sonrası gerçek DB'ye uygulandı; 15 kanonik PEG, 0 geçersiz PEG, 15 fee audit backfill + `instrument_id`; IBKR 63 işlem/hesaplar/enstrümanlar değişmedi. Denetim düzeltmeleri: PEG yalnız crypto USDT/USD (`CRYPTO`) ikincil enstrümanı için kabul edilir, 0014 non-kanonik PEG backfill'ini temizler ve downgrade no-op'tur; USDT-dışı eski işlemler NULL yöntemle korunur; partial DI candidate `PENDING_EVENT_OVERLAP`; imza eşleşmeli preview sayacı düzeltildi; pending semantic key dedupe ve UI pending etiket ayrımı eklendi. Pending sayaçları `di_ds_pending_rows`, `new_pending_source_rows`, `partial_new_pending_source_rows`, `already_pending_source_rows`, `total_pending_source_rows`, `total_pending_events` alanlarıyla ayrıştırıldı; eski `summary.pending_rows` DI/DS anlamını korur.
- **Doğrulama:** Backend pytest **607 passed, 1 skipped** (`BINANCE_REAL_CSV_PATH` dahil), migration/izole/gerçek CSV testleri; `ruff check app tests alembic` temiz; frontend **100 passed**, typecheck/lint/build temiz; gerçek DB integrity/fk temiz, 82 işlem (19 Binance + 63 IBKR), gerçek CSV same-file/remark preview toplam 5.009 pending satır / 4.903 olay. Ayrıntı D-037, D-038, D-039 ve STATUS.md.
