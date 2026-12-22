# MarketScope AI

**Local-first, tek kullanıcılı yatırım araştırma, teknik analiz ve portföy takip uygulaması.**

MarketScope AI; küresel hisse senetleri ve ETF'lerin doğrulanmış tarihsel fiyat verilerini yerel SQLite veritabanında saklar, teknik göstergeleri ve destek/direnç bölgelerini backend'de deterministik olarak hesaplar, Gemini API ile isteğe bağlı Türkçe araştırma raporları üretir ve çok para birimli portföyünüzü, yatırımcı profilinizi ve karar günlüğünüzü tek bir yerel arayüzde toplar.

> **Güncel durum (2026-12-22):** M0–M9.2 kapsamındaki özellikler geliştirilmiştir. M9.2 (onaylı portföy/profil AI değerlendirmesi) kodu tamamlanmış olup commit beklemektedir; `0006_investor_memory` ve `0007_portfolio_reviews` migration'ları mevcut kişisel veritabanına henüz uygulanmamıştır (sıfırdan kurulumda `alembic upgrade head` tüm migration'ları uygular). M9.2 için gerçek Gemini kabul testi henüz yapılmamış, testler `MockLLMProvider` ile doğrulanmıştır. Ayrıntılı durum ve doğrulama kayıtları için [docs/STATUS.md](docs/STATUS.md) ve [docs/ROADMAP.md](docs/ROADMAP.md) dosyalarına bakın.

**Dokümantasyon:** [Mimari](docs/ARCHITECTURE.md) · [Ürün Tanımı](docs/PRODUCT_BRIEF.md) · [Yol Haritası](docs/ROADMAP.md) · [Kararlar (ADR)](docs/DECISIONS.md) · [Güncel Durum](docs/STATUS.md) · [AI Araçları](docs/AI_TOOLS.md)

---

## Ekran Görüntüleri

Aşağıdaki ekran görüntüleri uygulamanın gerçek local build'i çalıştırılarak, **yalnızca sentetik veri içeren geçici bir demo veritabanı** ile alınmıştır. Gerçek kullanıcı veritabanı, kişisel hesap/bakiye bilgisi, API anahtarı veya gerçek Gemini çağrısı kullanılmamıştır.

### Yatırımcı Paneli ve Watchlist (`/`)

![Yatırımcı Paneli](docs/screenshots/dashboard.png)

### Grafik Çalışma Alanı ve Teknik Analiz (`/instrument/:id`)

![Grafik Çalışma Alanı](docs/screenshots/chart.png)

### Portföy Yönetimi (`/portfolio`)

![Portföy Yönetimi](docs/screenshots/portfolio.png)

### Yatırımcı Profili, Karar Günlüğü ve Onaylı AI Değerlendirmesi (`/investor`)

![Yatırımcı Hafızası](docs/screenshots/investor.png)

---

## MarketScope AI Nedir, Hangi Problemi Çözer?

Dağınık fiyat verileri, farklı para birimlerindeki pozisyonlar, broker ekstreleri ve yatırım kararlarının gerekçeleri genellikle ayrı araçlarda tutulur. MarketScope AI bunları **tek kullanıcı ve tek bilgisayar** için bir araya getirir:

- **Tekrarlanabilir teknik analiz:** İndikatörler ve destek/direnç seviyeleri frontend'de veya LLM'de değil, backend'de saf Python ile deterministik hesaplanır.
- **Güvenilir AI yorumu:** Gemini yalnızca doğrulanmış, kompakt ve sürümlü bir snapshot'ı yorumlar; ham OHLCV geçmişinin tamamı veya kullanıcının onaylamadığı portföy bilgileri gönderilmez.
- **Çok para birimli portföy muhasebesi:** İşlem defterinden ağırlıklı ortalama maliyet (WAC), nakit, gerçekleşmiş/gerçekleşmemiş K/Z, fiyat ve kur etkisi ayrıştırması hesaplanır; eksik fiyat veya kur tahmin edilmez, açıkça uyarılır.
- **Yatırımcı hafızası:** Risk toleransı, ufuk ve hedefler gibi profil bilgileri ile isteğe bağlı karar gerekçeleri sürümlü olarak saklanır; bağlamsal sorular yalnızca `/investor` sayfasında ve deterministik kurallarla önerilir.
- **Yerel gizlilik:** Veriler yerel SQLite'ta tutulur; bulut backend, çoklu kullanıcı veya otomatik veri paylaşımı yoktur. İnternet yalnızca piyasa verisi senkronizasyonu ve isteğe bağlı AI çağrıları için kullanılır.

**Kapsam dışı:** Otomatik alım-satım, emir iletimi, canlı broker API entegrasyonu (IBKR yalnızca manuel CSV içe aktarma ile desteklenir), canlı WebSocket fiyat akışı, çoklu kullanıcı/yetkilendirme, yatırım tavsiyesi veya uygunluk/getiri garantisi.

---

## Özellikler

### Yatırımcı Paneli ve Watchlist (`/`)

- İzleme listesi özeti: toplam enstrüman, günlük/haftalık trend dağılımı, veri kalitesi ve son senkronizasyon bilgisi.
- Aranabilir, filtrelenebilir ve sıralanabilir watchlist tablosu: son kapanış, günlük/haftalık trend, RSI 14, SMA 50 / SMA 200 ilişkisi, en yakın destek/direnç, veri tazeliği ve kaynak bilgisi.
- Enstrüman arama ile listeye ekleme, onaylı çıkarma (enstrüman ve OHLCV verisi silinmez) ve sıralamayı değiştirme.
- Tek enstrüman veya tüm watchlist için manuel senkronizasyon (`1d` + `1wk`); her enstrüman için ayrı başarı/hata raporu.
- Panel açılışı sağlayıcıya veya Gemini'ye otomatik istek göndermez; veri yalnızca kullanıcı senkronizasyonu ile güncellenir.
- Panelden manuel AI teknik raporu oluşturma veya mevcut rapora gitme.

### Grafikler ve Teknik Analiz (`/instrument/:id`)

- TradingView Lightweight Charts 5.4 ile mum grafiği; fiyat, hacim, RSI 14 ve MACD (12/26/9) panelleri.
- Açılabilir overlay'ler: SMA 20/50/200, EMA 12/26/50, Bollinger Bands (20/2) ve otomatik destek/direnç bölgeleri.
- Backend'de desteklenen 12 provider-native zaman aralığı: `1m, 2m, 5m, 15m, 30m, 1h, 90m, 1d, 5d, 1wk, 1mo, 3mo`. `4h` yoktur ve hiçbir zaman aralığı başka bir aralıktan resample edilmez; arayüz yalnızca o enstrüman için saklı verisi bulunan aralıkları gösterir.
- Tamamlanmamış bar davranışı: grafik saklı tüm barları gösterebilir; analiz snapshot'ı ve AI raporu yalnızca tamamlanmış barları kullanır. Günlük bar tamamlanması borsa seans takvimi + 30 dakika grace period ile belirlenir; haftalık Yahoo barları gerçek son işlem gününe yeniden zamanlanır.
- Teknik analiz endpoint'i (`GET /api/instruments/{id}/analysis`): SMA, EMA, RSI 14 (Wilder), MACD, Bollinger, ATR 14 (Wilder) ve son 250 bar üzerinden 5/5 pivot + tolerans kümelemeli destek/direnç bölgeleri. Tüm hesaplamalar backend'de yapılır; frontend hesap yapmaz.
- Veri yeterliliği açıkça raporlanır: 0 bar `insufficient`, 1–199 bar `partial`, 200+ bar `sufficient`; hazır olmayan göstergeler `null` ve kodlu uyarı döner.

### Gemini AI Teknik Raporları (M4.1)

- Manuel tetiklemeli, Türkçe ve arşivlenebilir teknik değerlendirme raporları.
- Günlük (`1d`, kısa vade) ve haftalık (`1wk`, orta/uzun vade) doğrulanmış snapshot'ları ayrı ayrı değerlendirir; iki vadenin göstergeleri birbirine karıştırılmaz. Haftalık veri yoksa veya yetersizse günlükten türetilmez ve raporda açıkça belirtilir.
- Gemini'ye ham OHLCV gönderilmez; kompakt, deterministik payload + SHA-256 hash kullanılır.
- Çıktı Pydantic şeması ve anlamsal doğrulamadan geçer: payload'da olmayan sayı/tarih/seviye, yasaklı tavsiye/garanti/olasılık ifadeleri reddedilir. Markdown ve sabit risk uyarısı backend'de üretilir.
- Aynı snapshot için yeniden kullanım (`reused: true`) ve `force=true` ile zorla yeniden üretim; eski v1 raporlar okunabilir kalır.
- Yeni rapor oluşturma ve senkronizasyon birbirinden bağımsızdır: veri senkronizasyonu asla AI çağrısı tetiklemez.

### Portföy Yönetimi (`/portfolio`)

- Çok para birimli işlem defteri: hesaplar (`TRY`, `USD`, `EUR`), alış, satış, para yatırma/çekme, ücret, temettü ve hesaplar arası transfer.
- Ağırlıklı ortalama maliyet (WAC) hesaplaması: alış komisyonları maliyete dahil edilir; satışlar mevcut pozisyonla sınırlıdır (açığa satış yoktur); negatif nakit engellenmez ve görünür kalır.
- Gerçekleşmiş ve gerçekleşmemiş K/Z; fiyat etkisi ve kur etkisi ayrıştırması; raporlama para birimi seçimi (`TRY` varsayılan, `USD`, `EUR`).
- Tarihsel maliyet için işlem tarihindeki kur, güncel değerleme için güncel kur kullanılır; işlem anı kurları sonradan değiştirilmez. İki gerçek kurun bulunduğu üçlü para birimi çaprazlarında kesin çapraz kur fallback'i uygulanır.
- Eksik fiyat veya kur tahmin edilmez: `missing_price`, `missing_historical_fx`, `missing_current_fx` uyarıları ve ayrıntılı `warning_details` döner. 5 takvim gününü aşan güncel fiyat/kur `stale_price` / `stale_fx` olarak işaretlenir; kullanılan FX kurları tarih ve yaş bilgisiyle gösterilir.
- Manuel varlıklar (altın, PPF, diğer) ve salt-eklemeli manuel değerleme geçmişi.
- Döviz kuru paneli: manuel kur girişi ve sağlayıcıdan iyi çaba (`USDTRY=X`, `EURTRY=X`, `EURUSD=X`) yenileme.
- **IBKR CSV içe aktarma:** IBKR Activity Statement (bölüm bazlı) ve Flex Query dosyaları için önizleme + açık onaylı atomik aktarım. Yalnızca `.csv` (≤10 MB / ≤50.000 satır), `utf-8-sig`/`cp1252`, formül hücresi reddi; dosya kalıcı saklanmaz/loglanmaz. Önizlemede satır bazında düzeltme, hesap seçimi, WAC ve IBKR gerçekleşmiş K/Z karşılaştırması, açık pozisyon ve nakit mutabakatı, mükerrer şüphesi işaretleme vardır. Aktarım SHA-256 dosya doğrulaması sonrası tek transaction'da yapılır; aynı işlem parmak iziyle mükerrer aktarım engellenir. Gerçek bir IBKR Activity Statement ile izole veritabanında kabul testi yapılmıştır.
- **Not:** Bu bir broker API entegrasyonu değildir; yalnızca manuel dışa aktarılan CSV dosyasının içe aktarılmasıdır. Gerçek kullanıcı veritabanına otomatik seed/aktarım yapılmaz.

### Yatırımcı Profili ve Karar Günlüğü (`/investor`)

- Beş alanlı yatırımcı profili: risk toleransı (`low/moderate/high`), yatırım ufku (`short/medium/long`), likidite ihtiyacı (`low/medium/high`), hedefler ve kısıtlar. Her kayıt yeni, değiştirilemez bir revizyon üretir; manuel düzenleme veya kısa öz-değerlendirme ile güncellenebilir. Otomatik/periyodik hatırlatma yoktur.
- Opsiyonel karar günlüğü: enstrüman, manuel varlık veya portföy düzeyi; zorunlu gerekçe (`thesis`), opsiyonel beklenti ve gözden geçirme tarihi. Güncellemeler ve kapatma yeni revizyon + değişiklik nedeniyle saklanır; eski görüş korunur. Kapalı karar ne servis katmanında ne de SQLite trigger'ı seviyesinde yeniden açılabilir.
- Deterministik ve LLM'siz bağlamsal sorular: gözden geçirme tarihi gelen açık karar önceliklidir; yoksa açık karar kaydı olmayan yeni pozisyon için gerekçe sorulur. Tek seferde en fazla bir soru gösterilir; "Şimdi değil" 7 gün erteler, "Gerek yok" koşul değişene kadar gizler; tüm sorular tercihlerden kapatılabilir. Sorular yalnızca `/investor` sayfasında görünür ve profil/karar işlemleri sağlayıcı veya AI çağırmaz.

### Onaylı Portföy ve Profil AI Değerlendirmesi (`/investor`)

- M4.1 teknik raporlarından ayrı, **yalnızca kullanıcının açık onayıyla** çalışan portföy + profil değerlendirmesi.
- `POST /api/portfolio/reviews/preview` sağlayıcı çağırmadan canonical JSON, SHA-256 `payload_hash`, tam payload ve dahil/hariç alan listesini döndürür.
- Varsayılan payload yalnızca raporlama para birimi dağılım/getiri yüzdelerini, yapılandırılmış profil enum'larını, açık kararların yapılandırılmış özetini ve kodlu veri kalitesi sayaçlarını içerir. Mutlak tutarlar ve serbest metinler (`objectives`, `constraints`, `thesis`, `expectation`, `change_reason`) yalnızca kullanıcı seçerse eklenir; hesap/broker adları, işlem notları, ham işlem defteri, hesap bazlı nakit ve profil değişiklik notu her zaman hariçtir. Açık kararlar deterministik olarak 25 kayıtla sınırlanır.
- Üretim `consent=true` + güncel `payload_hash` zorunludur; hash uyuşmazlığında sağlayıcı çağrılmadan 409 döner. Onay zamanı sunucu tarafından UTC kaydedilir; sağlayıcıya giden payload = onaylanan = arşivlenen payload'dır.
- Ayrı şema/sürüm doğrulaması; payload dışı sayı, alım-satım tavsiyesi, uygunluk puanı, hedef getiri ve garanti ifadeleri reddedilir. Aynı payload için `reused: true`, `force=true` ile yeni kayıt; arşiv/detay görüntüleme ve onaylı kalıcı silme vardır (silinen kayıt yeniden kullanılmaz).
- **Doğrulama durumu:** M9.2 backend ve frontend testleri izole veritabanı + `MockLLMProvider` ile geçmiştir; gerçek Gemini kabul testi henüz yapılmamıştır.

---

## Teknoloji Yığını ve Mimari

| Katman | Teknoloji |
| :--- | :--- |
| **Backend** | Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2.x, SQLite (WAL + foreign keys), Alembic, `uv`, Ruff, Pytest |
| **Analiz Motoru** | Saf Python deterministik hesaplama (harici sayısal kütüphane gerekmez) |
| **Frontend** | React 19, TypeScript, Vite, Tailwind CSS 4, TanStack Query 5, TradingView Lightweight Charts 5.4, Vitest |
| **Piyasa Verisi** | `MarketDataProvider` soyutlaması; adaptör `yfinance` (`auto_adjust=False`) |
| **Yapay Zekâ** | `LLMProvider` soyutlaması; `google-genai` SDK, model/adları `.env` üzerinden; testlerde `MockLLMProvider` |
| **Broker Verisi** | Yalnızca manuel IBKR CSV içe aktarma (parser + önizleme + onaylı aktarım) |

### Mimari Akış

```text
yfinance / Yahoo FX ──▶ [FastAPI + SQLite + Deterministik Analiz] ──▶ [React + Lightweight Charts 5.x]
                                   │
                                   ├──▶ Gemini API (yalnızca manuel ve doğrulanmış kompakt payload)
                                   └──▶ IBKR CSV (yalnızca kullanıcı dosyası, önizleme + onay)
```

- **Backend:** Sağlayıcı adaptörleri, OHLCV normalizasyonu/doğrulaması, sembol doğrulama, SQLite önbelleği, tüm teknik indikatör ve destek/direnç hesapları, portföy defteri/WAC, AI çıktı doğrulaması ve markdown üretimi burada yapılır.
- **Frontend:** Yalnızca API'den gelen hazır veriyi gösterir; grafikleri ve kullanıcı etkileşimlerini yönetir. **Frontend'de indikatör, destek/direnç veya portföy hesabı yapılmaz.**
- **LLM:** Yalnızca backend'in ürettiği kompakt snapshot'ı yorumlar; sinyal verisi, emir veya otomatik işlem üretmez. AI çağrıları yalnızca kullanıcının açık eylemiyle başlar.
- **Veri modeli (migration `0001`–`0007`):** Çekirdek tablolar (`instruments`, `instrument_provider_mappings`, `watchlist_items`, `ohlcv_bars`, `sync_states`, `ai_reports`), portföy tabloları (`portfolio_accounts`, `portfolio_transactions`, `manual_assets`, `manual_asset_valuations`, `fx_rates`), yatırımcı hafızası tabloları (`investor_profile_revisions`, `decision_entries`, `decision_revisions`, `investor_settings`, `prompt_dismissals`) ve onaylı AI değerlendirme arşivi (`portfolio_review_reports`). Parasal/miktar alanları `Decimal` olarak hesaplanır ve ölçekli `BigInteger` (`ScaledDecimal`) olarak saklanır.
- **Tek süreçli yerel mimari:** Sync eşzamanlılık kilidi ve AI üretim kilidi tek süreç içindir (localhost kullanımı için tasarlanmıştır; çok süreçli dağıtım için uygun değildir).

### Proje Yapısı

```text
warren-tool/
├── AGENTS.md
├── .env.example              # Kök ortam değişkeni şablonu (.env git dışıdır)
├── backend/
│   ├── pyproject.toml / uv.lock
│   ├── alembic/              # 0001..0007 migration'ları
│   ├── app/
│   │   ├── core/             # yapılandırma, log maskeleme
│   │   ├── db/               # SQLAlchemy modelleri, oturum, seed, yedekleme
│   │   ├── providers/        # yfinance, sağlayıcı soyutlamaları
│   │   ├── ai/               # Gemini/Mock sağlayıcıları, şemalar, doğrulama
│   │   ├── analysis/         # saf Python indikatörler, destek/direnç
│   │   ├── services/         # sync, dashboard, portföy, yatırımcı, raporlar
│   │   └── api/              # FastAPI rotaları ve şemaları
│   └── tests/                # izole DB + fake/mock sağlayıcı testleri
├── frontend/
│   ├── package.json / package-lock.json
│   └── src/
│       ├── api/              # backend istemcisi ve TanStack Query hook'ları
│       └── components/       # dashboard, chart, portfolio, investor, ai
└── docs/                     # STATUS, ROADMAP, ARCHITECTURE, DECISIONS, ekran görüntüleri
```

---

## Veri Kaynakları, Gecikmeler ve Bilinen Sınırlamalar

### Veri Kaynakları

| Kaynak | Kullanım | Notlar |
| :--- | :--- | :--- |
| **Yahoo Finance (`yfinance`)** | Hisse/ETF OHLCV, sembol metadata doğrulaması, FX kurları için iyi çaba yenileme | Resmî olmayan, gecikmeli/end-of-day veri; rate limit ve geçici hatalar olabilir. `auto_adjust=False`; ham OHLC analizde, `Adj Close` ayrı sütunda tutulur. |
| **Kullanıcı IBKR CSV dosyası** | Portföy işlem, nakit, temettü ve açık pozisyon verisi | Yalnızca manuel yükleme; Activity Statement ve Flex Query desteklenir; dosya kalıcı saklanmaz/loglanmaz. |
| **Gemini API (Google AI Studio)** | Manuel teknik rapor ve onaylı portföy/profil değerlendirmesi yorumu | API anahtarı yalnızca backend `.env` içinde tutulur; model adı yapılandırılabilir; anahtar yoksa diğer özellikler çalışmaya devam eder. |

### Veri Gecikmeleri ve Tazelik

- Fiyatlar **canlı kotasyon değildir**; gün sonu (EOD) veya gecikmeli sağlayıcı verisidir. Arayüzde "son kapanış" ve "son tamamlanan bar tarihi" açıkça etiketlenir.
- Varsayılan piyasa verisi önbellek TTL'i **6 saattir**; `refresh=true` veya manuel yenileme cache'i atlar. Sağlayıcı hatasında mevcut barlar korunur ve sync durumu `failed` işaretlenir.
- Günlük bar tamamlanması borsa seans kapanışı + 30 dakika grace period ile belirlenir (ABD/LSE/XETRA için hafta sonu, tatil ve DST dikkate alınır). Bilinmeyen borsalar muhafazakâr exchange-local gün dönümü fallback'i kullanır.
- Dashboard'da günlük veri >5 gün, haftalık veri >14 gün eskiyse `stale` olarak işaretlenir. Portföyde güncel fiyat/kur >5 takvim günü eskiyse `stale_price` / `stale_fx` uyarısı üretilir.
- Yahoo'nun tekil hatalı OHLCV satırları sessizce kabul edilmez; sınırlı sayıda satır (en fazla 25) loglanıp `data_delay_note` ile raporlanarak atlanır, sınır aşılırsa sync reddedilir.

### Bilinen Sınırlamalar

- **Yerel tek kullanıcı:** Kimlik doğrulama/yetkilendirme, çok kullanıcı ve bulut senkronizasyonu yoktur. Servisleri yalnızca `127.0.0.1` üzerinde dinletin; güvenilmeyen ağlara açmayın.
- **Tarayıcı/yfinance bağımlılığı:** `yfinance` resmî olmayan bir veri kaynağıdır; sağlayıcı değişiklikleri, rate limit veya geçici kesintiler sync'i etkileyebilir. Geçici DB testleri gerçek internet isteği yapmaz.
- **Sembol doğrulama:** Seed edilen 13 enstrümanın tamamı başlangıçta `is_verified=False` gelir; mapping metadata + tarihsel örnekle doğrulanmadan sync'e açılmaz. Yahoo metadata'sında ISIN bulunmadığından ISIN seviyesinde doğrulama yapılmaz.
- **Zaman aralıkları:** `4h` desteklenmez; hiçbir zaman aralığı başka bir aralıktan türetilmez/resample edilmez. Arayüz yalnızca saklı verisi olan aralıkları listeler.
- **Portföy:** Açığa satış yoktur; negatif nakit engellenmez. Fiyatlar ham olduğundan kurumsal işlemlerde (split vb.) maliyet düzeltmesi otomatik yapılmaz. FX yenileme sağlayıcıya bağlı iyi çabadır; başarısız paritelerde manuel kur gerekir. Temettüler tek nakit satırıdır; stopaj/vergi IBKR importunda ayrı FEE satırı olarak aktarılabilir.
- **IBKR import:** Yalnızca desteklenen Activity Statement / Flex Query şemaları; `Fees` bölümü çift sayım riski nedeniyle ayrıca işlenmez, komisyon işlem satırından alınır. Belirsiz eşleşmeler önizlemede uyarı/atlanabilir satır olarak görünür; gerçek aktarım öncesi kullanıcı onayı ve ilgili enstrüman seed'i gerekir.
- **AI doğrulaması:** M4.1 gerçek Gemini üretimiyle doğrulanmıştır (2026-12'de `gemini-3.5-flash-lite` ile kabul testi); M9.2 gerçek Gemini kabul testi henüz beklemektedir. Gemini sağlayıcı zaman zaman 503/rate-limit döndürebilir; başarısız denemeler rapor üretmez.
- **Mevcut kullanıcı veritabanı:** M9.1/M9.2 migration'ları (`0006`, `0007`) mevcut kişisel veritabanına uygulanmadı; uygulama öncesi yedek + `PRAGMA integrity_check` + açık kullanıcı onayı gerekir. M8.1 yeni enstrüman seed'i (EQAC, FUSD, SMH-LSE) de kullanıcı DB'sine ayrıca uygulanmalıdır.
- **Lisans/atıf:** Grafik arayüzü TradingView Lightweight Charts 5.4 kullanır (Apache License 2.0); atıf `frontend/NOTICE` ve arayüz altbilgisinde yer alır.

---

## Gizlilik ve Güvenlik

- **Yerel veri:** Ana veritabanı varsayılan olarak `backend/data/marketscope.db` konumundadır; `*.db`, `*.db-wal`, `*.db-shm`, `*.sqlite*`, `backups/`, `.env`, `.env.*` (`.env.example` hariç) ve `*.csv` dosyaları `.gitignore` ile Git dışında tutulur. Yedekler de kişisel portföy verisi içerir; asla paylaşılmamalı veya commit edilmemelidir.
- **API anahtarları:** Gemini anahtarı yalnızca backend'in okuduğu kök `.env` dosyasında tutulur; frontend'e gönderilmez, loglarda `SecretStr` ve maskeleme filtresiyle korunur. `.env.example` içinde gerçek anahtar bulunmaz.
- **AI veri minimizasyonu:** Teknik raporlarda Gemini'ye ham OHLCV değil kompakt doğrulanmış snapshot gönderilir. Portföy değerlendirmesinde önizleme + açık onay + payload hash zorunludur; varsayılan payload hesap/broker adı, işlem notu veya ham işlem defteri içermez. Mutlak tutar ve serbest metinler yalnızca kullanıcı seçerse eklenir.
- **Broker CSV'leri:** Kullanıcı tarafından yüklenen IBKR dosyası kalıcı olarak saklanmaz veya loglanmaz; yalnızca önizleme/aktarım sırasında işlenir. CSV dosyaları Git'e eklenmez.
- **Otomatik AI yok:** Veri senkronizasyonu, panel açılışı veya portföy işlemleri Gemini çağrısı tetiklemez; AI yalnızca kullanıcının manuel eylemiyle çalışır.
- **Ağ sınırı:** Uygulamada kullanıcı oturumu/şifre yoktur; localhost dışına açılmamalıdır.

---

## Gereksinimler (Windows 11)

- Windows 11 + PowerShell
- Git (depoyu klonlamak için)
- [`uv`](https://docs.astral.sh/uv/) (Python 3.12+ yönetir; ayrıca Python kurmanız gerekmez)
- Node.js `>=20.19.0` ve npm `>=10.0.0` (doğrulanan Node sürümü: `v24.10.0`)
- Bağımlılık kurulumu, piyasa verisi senkronizasyonu ve AI için internet erişimi
- Gemini özelliklerini kullanmak için Google AI Studio hesabı ve API anahtarı (opsiyonel; diğer özellikler anahtarsız çalışır)

> **PowerShell notu:** Bu makinede PowerShell script yürütme politikası `npm`/`npx` komutlarını engellerse aynı komutları `npm.cmd` / `npx.cmd` ile çalıştırın (örnek: `npm.cmd run dev`).

---

## Windows 11 Üzerinde Sıfırdan Kurulum

### 1. Depoyu Klonlayın

```powershell
git clone <depo-url-adresi> warren-tool
cd warren-tool
```

### 2. Ortam Değişkenlerini Hazırlayın

Kök dizindeki şablonu kopyalayın ve **asla Git'e eklemeyin**:

```powershell
Copy-Item .env.example .env
```

Backend ayarları kök `.env` dosyasını (backend çalışma dizininden `../.env`) okur. Varsayılan değerler:

| Değişken | Varsayılan | Açıklama |
| :--- | :--- | :--- |
| `APP_NAME` | `MarketScope AI` | Uygulama adı |
| `APP_ENV` | `development` | Ortam etiketi |
| `LOG_LEVEL` | `INFO` | Log seviyesi |
| `DATABASE_URL` | `sqlite:///./data/marketscope.db` | SQLite yolu; `backend` dizininden çalıştırıldığında `backend/data/marketscope.db` olur |
| `MARKET_DATA_CACHE_TTL_HOURS` | `6` | Piyasa verisi önbellek süresi (saat) |
| `GEMINI_API_KEY` | boş | Gemini API anahtarı; boşsa AI kapalı kalır |
| `GEMINI_MODEL` | boş | Kullanılacak Gemini model adı; AI için doldurulmalıdır |
| `GEMINI_TIMEOUT_SECONDS` | `60` | AI sağlayıcı zaman aşımı (5–300 saniye) |
| `GEMINI_THINKING_LEVEL` | `medium` | `minimal`, `low`, `medium`, `high`, `xhigh` |
| `GEMINI_MAX_OUTPUT_TOKENS` | `12288` | Düşünme + rapor çıktısı token bütçesi (1024–65536) |

Frontend ayarları opsiyoneldir; varsayılan olarak Vite `/api` isteklerini `http://127.0.0.1:8000` adresine proxy'ler:

```powershell
# Sadece farklı bir backend adresi kullanacaksanız:
Copy-Item frontend/.env.example frontend/.env
```

`frontend/.env` değişkenleri: `VITE_API_BASE_URL=/api` ve `VITE_DEV_PROXY_TARGET=http://127.0.0.1:8000`.

### 3. Gemini API Kurulumu (Opsiyonel AI Özellikleri İçin)

1. [Google AI Studio](https://aistudio.google.com/) üzerinden bir API anahtarı oluşturun.
2. Kök `.env` dosyasını açıp **backend'e özel** olarak doldurun:

   ```dotenv
   GEMINI_API_KEY=<AI-Studio-anahtariniz>
   GEMINI_MODEL=gemini-3.5-flash-lite
   ```

   Model adı hesabınızda erişilebilen bir Gemini modeli olmalıdır. Bu depodaki gerçek üretim doğrulaması 2026-12'de `gemini-3.5-flash-lite` ile yapılmıştır; `.env.example` içinde örnek olarak geçen `gemini-4-hydrogen` sağlayıcı tarafında dönem dönem 503 "high demand" döndürebilir. `GEMINI_MODEL` boş bırakılırsa AI yapılandırma hatası verir.

3. Anahtarı **hiçbir zaman** frontend dosyalarına, ekran görüntülerine, loglara veya Git'e eklemeyin. Değişiklikten sonra backend'i yeniden başlatın.
4. Anahtar yokken uygulamanın piyasa verisi, grafik, portföy ve yatırımcı özellikleri çalışır; yalnızca AI rapor/değerlendirme uçları yapılandırma hatası döner.
5. Testler gerçek API çağrısı yapmaz (`MockLLMProvider` / fake sağlayıcılar kullanılır).

### 4. Backend Bağımlılıkları, Migration ve Seed

```powershell
cd backend
uv sync
uv run alembic upgrade head
uv run alembic current
uv run python -m app.db.seed
```

- `uv sync`, `uv.lock` ile uyumlu sanal ortamı ve bağımlılıkları kurar.
- `alembic upgrade head` boş bir SQLite dosyasında `0001`–`0007` migration'larının tamamını oluşturur. Uygulama başlangıçta migration'ları otomatik çalıştırmaz.
- `python -m app.db.seed` idempotent seed çalıştırır: **13 enstrüman** ve **13 `yfinance` mapping'i** oluşturur. Tüm mapping'ler başlangıçta `is_verified=False` durumundadır; hiçbiri varsayımla doğrulanmış sayılmaz.

### 5. Backend'i Başlatın

```powershell
cd backend
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Kontrol uçları:

- Liveness: `http://127.0.0.1:8000/api/health`
- Readiness (SQLite bağlantısı + WAL + foreign keys): `http://127.0.0.1:8000/api/health/ready`

### 6. İlk Veri: Sembol Doğrulama ve Senkronizasyon

Seed sonrası watchlist boştur ve mapping'ler doğrulanmamıştır. Önce enstrüman ID'lerini alın, ardından mapping'i sağlayıcı metadata'sı ve tarihsel örnekle doğrulayın; sonra veriyi senkronize edin:

```powershell
# Enstrüman listesi ve ID'ler
Invoke-RestMethod "http://127.0.0.1:8000/api/instruments"

# Mapping doğrulama (provider_name: yfinance)
Invoke-RestMethod -Method Post "http://127.0.0.1:8000/api/instruments/{instrument_id}/mappings/yfinance/verify"

# Günlük ve haftalık veri senkronizasyonu (6 saatlik cache; refresh=true cache'i atlar)
Invoke-RestMethod -Method Post "http://127.0.0.1:8000/api/instruments/{instrument_id}/sync?timeframe=1d"
Invoke-RestMethod -Method Post "http://127.0.0.1:8000/api/instruments/{instrument_id}/sync?timeframe=1wk&refresh=true"
```

- Doğrulanmamış veya pasif enstrümanların mapping'i sync'e girmez; sync hatası kullanıcıya açıkça raporlanır.
- Arayüzde `/` panelindeki arama kutusuyla enstrümanları watchlist'e ekleyebilir; doğrulanmış mapping'ler için tek/toplu senkronizasyonu panelden başlatabilirsiniz.
- Sync veya dashboard açılışı AI çağrısı tetiklemez; AI raporu yalnızca butonla manuel üretilir.

### 7. Frontend Bağımlılıkları ve Geliştirme Sunucusu

Backend çalışırken **ikinci bir PowerShell terminalinde**:

```powershell
cd frontend
npm install
npm run dev
```

Tarayıcı adresi: `http://127.0.0.1:5173`

- Vite geliştirme sunucusu `/api` isteklerini `http://127.0.0.1:8000` adresine proxy'ler; bu nedenle ayrı CORS ayarı gerekmez.
- Sayfalar: `/` Yatırımcı Paneli, `/instrument/:id` grafik çalışma alanı, `/portfolio` portföy yönetimi, `/investor` yatırımcı hafızası ve onaylı AI değerlendirmesi.
- Arayüzde ilk açılışta watchlist boşsa `/` panelindeki arama kutusundan (ör. `AAPL`, `Vanguard`, `MSFT`) enstrüman ekleyebilirsiniz; veri görünmesi için ilgili enstrümanın mapping'i doğrulanmış ve `1d`/`1wk` verisi senkronize edilmiş olmalıdır. İlk kez denemek için `AAPL` gibi bilinen bir sembolle başlayabilirsiniz.
- Build alma (`npm run build`) yalnızca üretim çıktısını `frontend/dist/` altına üretir; yerel geliştirme akışı için `npm run dev` kullanın.

---

## Veritabanı Migration, Yedekleme ve Geri Yükleme

### Migration'lar

Alembic, veritabanı adresini `.env` / ortam değişkenlerindeki `DATABASE_URL` üzerinden okur. `backend` dizininden çalıştırıldığında varsayılan dosya `backend/data/marketscope.db` olur.

```powershell
cd backend
uv run alembic current
uv run alembic upgrade head
```

Yeni migration'ları veya kurulumu gerçek veritabanına dokunmadan denemek için ayrı bir disposable SQLite dosyası kullanabilirsiniz:

```powershell
$env:DATABASE_URL = "sqlite:///C:/Temp/marketscope-demo.db"
uv run alembic upgrade head
```

**Mevcut kullanıcı veritabanı için güvenli yükseltme sırası:**

1. Backend'i durdurun.
2. Yedek alın ve `PRAGMA integrity_check` sonucunun `ok` olduğunu doğrulayın (aşağıya bakın).
3. `uv run alembic current` ile mevcut revizyonu kontrol edin.
4. `uv run alembic upgrade head` çalıştırın.
5. `uv run alembic current` ve `PRAGMA integrity_check` ile doğrulayın; backend'i başlatıp `/api/health/ready` kontrolü yapın.

- Mevcut veritabanınız `0005_portfolio_ledger` seviyesindeyse `0006_investor_memory` ve `0007_portfolio_reviews` migration'ları henüz uygulanmamış olabilir; bu iki migration eklemelidir ve mevcut tabloları değiştirmez. Yine de önce yedek zorunludur.
- Downgrade yalnızca yedekli/geliştirme ortamında veya disposable DB'de tercih edilmelidir; gerçek veride önce yedek ve bütünlük kontrolü gerekir.

Bütünlük kontrolü:

```powershell
cd backend
uv run python -c "import sqlite3; print(sqlite3.connect('data/marketscope.db').execute('PRAGMA integrity_check').fetchone()[0])"
```

### Yedekleme

SQLite online backup API'si (`Connection.backup`) kullanılır; uygulama çalışırken tutarlı yedek alınır ve her yedek `PRAGMA integrity_check` ile doğrulanır. Varsayılan hedef, veritabanının yanındaki `backups/` dizinidir (`backend/data/backups/marketscope-<YYYYMMDD-HHMMSS>.db`).

```powershell
cd backend

# CLI ile yedekle (JSON özet ve integrity_check sonucu basar)
uv run python -m app.db.backup

# Farklı bir dizine yedekle
uv run python -m app.db.backup --output-dir ..\backups
```

Backend çalışırken HTTP üzerinden de yedek alınabilir:

```powershell
Invoke-RestMethod -Method Post "http://127.0.0.1:8000/api/db/backup"
Invoke-RestMethod "http://127.0.0.1:8000/api/db/backups"
```

- `POST /api/db/backup` yeni yedek oluşturur (201) ve `integrity_check` sonucunu döner; `GET /api/db/backups` mevcut yedekleri listeler.
- HTTP uçları güvenlik nedeniyle yalnızca veritabanının yanındaki varsayılan yedek dizinine yazar; keyfî dosya sistemi yolu kabul etmez. Farklı dizin için CLI'daki `--output-dir` kullanılır.
- Yedek dosyaları kişisel veri içerir; `.gitignore` kapsamındadır.

### Geri Yükleme

1. Backend'i durdurun.
2. Mevcut veritabanını (ve varsa eski `marketscope.db-wal` / `marketscope.db-shm` dosyalarını) ayrı bir yere taşıyın; eski WAL dosyalarının yeni kopyayla karışmaması gerekir.
3. Doğrulanmış yedek dosyasını `backend/data/marketscope.db` olarak kopyalayın.
4. Açmadan önce bütünlük kontrolünü çalıştırın; sonuç `ok` olmalıdır:

   ```powershell
   cd backend
   uv run python -c "import sqlite3; print(sqlite3.connect('data/marketscope.db').execute('PRAGMA integrity_check').fetchone()[0])"
   ```

5. Backend'i başlatın, `GET /api/health/ready` ve arayüz üzerinden verileri kontrol edin.

---

## Testleri Çalıştırma ve Geliştirme Akışı

### Günlük Geliştirme Akışı

1. Terminal 1: `cd backend; uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000`
2. Terminal 2: `cd frontend; npm run dev`
3. Değişikliklerden sonra backend ve frontend test/lint kontrollerini çalıştırın.
4. Mimari kararları `docs/DECISIONS.md`'ye, güncel durumu `docs/STATUS.md`'ye kaydedin; `docs/ROADMAP.md` ve ilgili dokümanları güncel tutun.
5. Gerçek kullanıcı veritabanı ve `.env` üzerinde migration/deney yapmadan önce yedek alın; testler için her zaman geçici/izole SQLite dosyası kullanın.

### Backend Test ve Kalite Kontrolleri

```powershell
cd backend
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
```

- Testler geçici SQLite veritabanı ve fake/mock sağlayıcılar kullanır; gerçek internet veya Gemini çağrısı yapmaz.
- Test kapsamı; migration upgrade/downgrade turları, OHLCV doğrulaması, indikatörler, destek/direnç, grafik sözleşmesi, sync, dashboard, watchlist, portföy hesaplama/API/IBKR import, yedekleme, yatırımcı hafızası ve onaylı portföy AI değerlendirmesi (mock provider) dahildir.

### Frontend Test, Lint, Type-Check ve Build

```powershell
cd frontend
npm test
npm run lint
npm run typecheck
npm run build
```

- Windows PowerShell'de script politikası engellerse `npm.cmd test`, `npm.cmd run lint`, `npm.cmd run typecheck`, `npm.cmd run build` kullanın.
- `npm run build` önce type-check çalıştırır, ardından Vite build alır. Büyük chunk (>500 kB) uyarısı bilinen bir uyarıdır, build hatası değildir.

### Geliştirme İlkeleri

- İndikatörler ve destek/direnç yalnız backend'de deterministik hesaplanır; frontend veya LLM hesap yapmaz.
- Gemini yalnızca doğrulanmış kompakt snapshot'ı yorumlar; sync AI tetiklemez; AI çıktısı şema + anlamsal doğrulamadan geçmeden kaydedilmez.
- Enstrüman kimliği `(symbol, exchange, currency)` + doğrulanmış `provider_symbol` ile tanımlanır; bozuk/eksik OHLCV sessizce kabul edilmez.
- `4h`/resampling yoktur; provider-native timeframe registry'si tek kaynaktır.
- `.env`, API anahtarları, gerçek kullanıcı DB'si, broker CSV'leri ve kişisel veriler Git'e girmez.
- Yeni bir mimari karar için `docs/DECISIONS.md`'ye ADR ekleyin; kullanıcı onayı olmadan gerçek veritabanına migration uygulamayın.
