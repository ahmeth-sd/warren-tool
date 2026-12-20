# MarketScope AI — Mimari ve Ürün Kararları (ADR)

Onaylanmış kararlar burada kayıtlıdır. Gerçek bir teknik çelişki veya yeni kullanıcı kararı olmadıkça bu kararlar tekrar tartışmaya açılmaz. Doğrulanmamış noktalar `PENDING VALIDATION` veya `OPEN QUESTION` olarak işaretlenir.

---

## D-001: Fiyat Düzeltme Politikası (`auto_adjust=False`)
- **Durum:** Onaylandı (`yfinance` davranışı M1'de `PENDING VALIDATION`).
- **Karar:**
  - `yfinance` verisi `auto_adjust=False` ile çekilir.
  - Teknik analiz ve mum grafikleri ham/OHLC fiyatlarını kullanır.
  - `Adj Close` değeri `ohlcv_bars` tablosunda ayrı bir sütun olarak korunur.
  - Temettü düzeltilmiş fiyatlarla teknik analiz fiyatları birbirine karıştırılmaz.
  - Kullanılan fiyat serisinin niteliği UI ve rapor metadata'sında açıkça belirtilir.
- **Doğrulama Gereksinimi (`PENDING VALIDATION`):** M1'de `yfinance` kütüphanesinin `auto_adjust=False` modunda hisse bölünmelerini (split) OHLC'ye yansıtıp yansıtmadığı gerçek çağrı/dokümantasyonla doğrulanacak ve split kaynaklı tarihsel fiyat sürekliliği kontrol mekanizması netleştirilecektir.

## D-002: Python Paket ve Bağımlılık Yönetimi
- **Durum:** Onaylandı.
- **Karar:** Python bağımlılıkları `uv` ile yönetilir; `pyproject.toml` temel yapılandırma dosyasıdır ve deterministik kurulum için lock dosyası (`uv.lock`) kullanılır.

## D-003: Gemini Rapor Üretimi ve AI Soyutlaması
- **Durum:** Onaylandı (Model adı M4'te `PENDING VALIDATION`).
- **Karar:**
  - AI raporları **yalnızca kullanıcının manuel talebiyle** üretilir; veri senkronizasyonu otomatik AI raporu tetiklemez.
  - Kullanıcı aynı enstrüman ve zaman aralığı için önceki raporları arşivden görüntüleyebilir.
  - Gemini entegrasyonu `google-genai` SDK üzerinden bir `LLMProvider` soyutlaması arkasında tutulur.
  - Model adı kodda sabitlenmez; environment/config üzerinden yönetilir.
- **Doğrulama Gereksinimi (`PENDING VALIDATION`):** M4 aşamasında güncel Gemini model seçenekleri ve `google-genai` SDK kullanım biçimi Context7 ile doğrulanacaktır.

## D-004: Piyasa Verisi Önbellek (Cache) Politikası
- **Durum:** Onaylandı.
- **Karar:**
  - Günlük (`1d`) ve haftalık (`1wk`) tarihsel veriler için varsayılan önbellek süresi (TTL) **6 saat**tir.
  - Kullanıcı arayüzden istediği zaman manuel yenileme tetikleyebilir.
  - İleride yeni zaman dilimleri (ör. saatlik) eklendiğinde TTL zaman dilimi bazında ayrı yapılandırılabilir olacak şekilde tasarlanır.

## D-005: `VWCE` ve Enstrüman Sembol Eşlemesi
- **Durum:** Onaylandı (Tüm başlangıç sembolleri M1'de `PENDING VALIDATION`).
- **Karar:**
  - `VWCE` (XETRA, EUR) dâhil hiçbir enstrümanın `yfinance` sembolü varsayımla sabitlenmez.
  - Enstrüman tanımlamada `(symbol, exchange, currency)` ve `provider_symbol` birlikte ele alınır.
  - Sağlayıcıdan alınan metadata (`exchange`, `currency`) ve tarihsel fiyat verisi doğrulanmadan enstrüman aktif senkronizasyona açılmaz.
  - Aynı ETF'nin farklı borsalardaki listeleri ayrı enstrüman kayıtları olarak tutulur.

## D-006: Geliştirme Yol Haritası
- **Durum:** Onaylandı.
- **Karar:** Geliştirme **M0 → M5** aşamalı planına göre yürütülür ([ROADMAP.md](ROADMAP.md)). Her aşama önceki aşamanın kabul kriterleri ve testleri tamamlanmadan kapatılmaz.

## D-007: M2 Teknik Analiz Motoru Yöntemleri
- **Durum:** Onaylandı (M2 uygulaması; O-003 kapatılır).
- **Karar:**
  - Hesaplamalar saf Python ile yapılır; pandas/NumPy/SciPy doğrudan bağımlılığı eklenmez (yfinance'in dolaylı bağımlılıkları analiz katmanında kullanılmaz). İmzalar dizi tabanlı olduğu için ileride aynı sözleşmeyle değiştirilebilir.
  - Seri: SMA 20/50/200, EMA 12/26/50 (EMA20 dahil değil), RSI 14 (Wilder), MACD 12/26/9, Bollinger Bands 20/2 (popülasyon standart sapması), ATR 14 (Wilder).
  - EMA ilk değeri ilk `n` kapanışın SMA'sıdır; sonraki adımlarda `k = 2/(n+1)`. RSI ilk ortalamaları ilk 14 delta'dan alır; ATR ilk değeri ilk 14 True Range'in ortalamasıdır (ilk TR ikinci barda). MACD signal, MACD line serisinin SMA-seed EMA'sıdır (line ilk 26. barda, signal/histogram ilk 34. barda geçerli).
  - RSI kenar durumları: kayıp yok + kazanç var → 100; kazanç yok + kayıp var → 0; ikisi de yok → 50.
  - Hesap girdisi ham OHLC'dir (D-001); `adj_close` kullanılmaz. Hesap sırasında yuvarlama yapılmaz; yalnızca snapshot oluşturulurken 6 ondalığa yuvarlanır. Hesaplamalar nedenseldir (look-ahead yok); yetersiz geçmişte değer `null` + kodlu uyarı döner, geçersiz period gibi programcı hataları `ValueError` üretir.
  - Girdi doğrulaması analiz katmanındadır: NaN/±inf kabul edilmez; OHLC değerleri finite ve pozitif olmalı, high/low ilişkileri tutarlı olmalı, `volume` (varsa) finite, negatif olmayan bir tamsayı ve `adj_close` (varsa) finite/pozitif olmalıdır. İhlal açık `ValueError` üretir ve snapshot üretilmez (service bunu `AnalysisValidationError` olarak bağlamıyla yükseltir, route 500 döner). Normal akışta M1 normalizasyonu aynı invariantları ingestion'da zaten garanti ettiği için davranış değişmez; koruma, DB bozulması/bypass senaryosuna karşıdır.
  - Destek/direnç: 5/5 kesin pivotlar (plato pivot sayılmaz, sağ 5 bar oluşmadan pivot onaylanmaz), son 250 günlük bar, tolerans `max(fiyat × %1, ATR14 × 0.5)`, ayrı high/low kümelemesi; bölge alanları `zone_low/zone_high/level/touches/strength/last_touch_date` (`strength = touches`). Detector önem sırası: touches ↓, son dokunuş ↓, uzaklık ↑, level ↑. Snapshot fiyata en yakın 3 destek + 3 direnç içerir. Kümeleme toleransı, aday pivotun **o anki küme ortalamasına** mesafesine göre değerlendirilir ve ortalama her eklemede yeniden hesaplanır; bu zincirleme davranış nedeniyle bir bölgenin genişliği (`zone_high - zone_low`) nominal toleransı aşabilir. Tolerans bir bağlantı eşiğidir, küme çapı garantisi değildir; gerçek genişlik bölge alanlarından okunur.
  - Snapshot tek kanonik sürümlü Pydantic sözleşmesidir (`schema_version: 1.0.0`); `/api/instruments/{id}/analysis` yalnızca saklı `1d` barları okur, provider/sync çağırmaz. `last_close` saklı son günlük barın kapanışıdır, canlı fiyat değildir.
  - Veri yeterliliği: 0 bar `insufficient`, 1–199 bar `partial`, 200+ bar `sufficient`. İndikatörler tüm saklı günlük geçmişi kullanır; S/R son 250 barla sınırlıdır.

## D-008: M3 Grafik Verisi Sözleşmesi ve Frontend Grafik Mimarisi
- **Durum:** Onaylandı (M3 uygulaması).
- **Karar:**
  - M2 analiz snapshot'ı (`TechnicalAnalysisSnapshot`, `schema_version: 1.0.0`) ve `/analysis` **değişmez**. Snapshot yalnızca son değerleri taşır ve M4 LLM girdisi olarak kompakt kalır.
  - Grafikler için ayrı, salt-okunur ve sürümlü bir read-model eklendi: `GET /api/instruments/{instrument_id}/chart-data?timeframe=1d|1wk&limit=1..5000` (varsayılan 500). Endpoint provider çağırmaz, DB'ye yazmaz; yalnızca saklı barları okur.
  - İndikatörler (SMA 20/50/200, EMA 12/26/50, RSI 14 Wilder, MACD 12/26/9, Bollinger 20/2) **tüm saklı geçmişte** M2 fonksiyonlarıyla hesaplanır, ardından son `limit` bar dilimlenir. Bu, SMA-200 gibi yavaş göstergelerin pencere başında doğru kalması için zorunludur.
  - `bars` ve `series.*` aynı uzunluktadır ve indeksle hizalıdır; ısınma dönemleri JSON `null` olarak döner. Değerler yalnızca response oluşturulurken 6 ondalığa yuvarlanır.
  - Metadata: `bar_count` dönen bar sayısı, `history_bar_count` hesapta kullanılan tam geçmiş, `first_bar_date` dönen dilimin ilk tarihi, `as_of_bar_date` tam geçmişin son bar tarihi, `last_close` tam geçmişin son saklı kapanışıdır (canlı fiyat değildir). `data_sufficiency` tam geçmişe göre hesaplanır ve `limit` değişiminden etkilenmez.
  - Destek/direnç seçili timeframe'in son 250 barından M2 `PivotClusterSupportResistanceDetector` ile hesaplanır; snapshot ile aynı `nearest_zones` yardımcısı kullanılarak fiyata en yakın 3 destek + 3 direnç döndürülür (günlük parity testi zorunlu).
  - `1wk` serileri yalnızca saklı haftalık barlardan üretilir; frontend günlük barlardan haftalık resampling yapmaz. Haftalık veri yoksa boş veri + `insufficient` + `no_bars` döner ve UI Türkçe veri hazırlama yönlendirmesi gösterir.
  - Boş veri HTTP 200 + boş `bars/series`; bilinmeyen enstrüman 404; geçersiz parametre 422; bozuk saklı veri 500 (`AnalysisValidationError`, M2 ile aynı yaklaşım).
  - Frontend hiçbir indikatör veya S/R hesabı yapmaz; adapter'lar yalnızca API değerlerini Lightweight Charts biçimine eşler: çizgi serileri `{time, value}`, mumlar `{time, open, high, low, close}`, hacim/MACD histogramı renkli `{time, value, color}`. `null` noktaları atlanır. `bar_date` doğrudan `YYYY-MM-DD` BusinessDay string'i olarak kullanılır; saat dilimi dönüşümü yapılmaz.
  - Grafik: TradingView Lightweight Charts `^5.4.0`, v5 `addSeries(definition, options, paneIndex)` API'si; tek chart içinde pane 0 fiyat + overlay'ler, pane 1 hacim, pane 2 RSI, pane 3 MACD. Chart bir kez oluşturulur, veri değişiminde `setData`, görünürlükte `applyOptions({visible})`/`pane.setVisible`, unmount'ta `chart.remove()` kullanılır. `autoSize` aktiftir. Lisans gereği `NOTICE` dosyası ve UI'da TradingView atıf bağlantısı korunur.

## D-009: M4 Gemini AI Rapor Üretimi, Doğrulama ve Arşiv
- **Durum:** Onaylandı (M4 uygulaması; O-004 kapatılır — varsayılan model adı `.env` üzerinden, gerçek çağrı kullanıcı anahtarıyla ilk üretimde doğrulanacak).
- **Karar:**
  - Gemini entegrasyonu ayrı bir provider katmanındadır: `LLMProvider` arayüzü, `GeminiProvider` (`google-genai` SDK, tek seferlik stateless `generate_content` + JSON structured output, `response_schema` ile) ve test amaçlı `MockLLMProvider`. Otomatik retry yoktur; timeout `GEMINI_TIMEOUT_SECONDS` (varsayılan 60, 5–300) ile yapılandırılır ve SDK `HttpOptions.timeout` + `asyncio.wait_for` ile uygulanır. SDK exception'ları provider sınırında iç hata tiplerine çevrilir, API yanıtına sızmaz.
  - Model adı koda sabitlenmez; `GEMINI_MODEL` env üzerinden okunur (`.env.example` önerisi: `gemini-4-hydrogen`). API anahtarı yalnızca backend `.env`'indedir; loglara, frontend'e veya Git'e yazılmaz.
  - Gemini'ye yalnızca M2 snapshot'ından türetilen kompakt, deterministik JSON payload gönderilir (enstrüman kimliği, zaman dilimi, son tarih/kapanış, veri kalitesi, indikatörler, S/R bölgeleri, parametreler, pack/prompt/schema sürümleri). Ham OHLCV, `adj_close`, DB instrument_id ve kişisel veri gönderilmez. Payload'ın kanonik JSON'undan SHA-256 hash hesaplanır (`generated_at` hariç tutulur).
  - İki ayrı Pydantic şeması kullanılır: Gemini'nin `response_schema`'sına verilen, defaultsuz/`const`suz ve tüm alanları zorunlu `AIReportDraft`; doğrulama/depolama için literal ve uzunluk sınırları olan `AIReportContent`. Gemini Markdown üretmez; Markdown backend'de deterministik renderer ile, sabit yatırım riski uyarısı eklenerek oluşturulur.
  - Doğrulama katmanları: Pydantic şema + anlamsal doğrulama (tarih eşleşmesi, yapılandırılmış fiyat referanslarının gerçek snapshot seviyelerine eşleşmesi, serbest metindeki sayıların fiyat/yüzde/periyot/sayım/tarih sınıflarına ayrıştırılması, yasak garanti/emir ifadeleri, kısmi veride veri sınırlamaları zorunluluğu). Snapshot ile doğrulanamayan iddia raporu reddeder; rapor kaydedilmez.
  - Tekrar kullanım anahtarı: `(instrument_id, timeframe, snapshot_hash, provider_name, model_name, prompt_version, schema_version)`. `force=true` bu kontrolü atlar. Aynı `(instrument_id, timeframe)` için süreç içi tek üretim kilidi vardır (localhost MVP; çok süreçli dağıtımda süreçler arası koruma sağlamaz). DB transaction'ı LLM çağrısı boyunca açık tutulmaz; kayıt yalnızca tüm doğrulamalar sonrası yapılır.
  - API: `POST /api/instruments/{id}/ai-reports` (yeni rapor 201 + `Location`, reuse 200 + `reused: true`), `GET /api/instruments/{id}/ai-reports` (arşiv listesi), `GET /api/ai-reports/{id}` (detay). Hata eşlemesi: 404 bulunamadı, 422 yetersiz veri/desteklenmeyen timeframe, 409 eşzamanlı üretim, 503 yapılandırma/rate limit, 504 timeout, 502 auth/provider/geçersiz çıktı, 500 DB. v1'de yalnızca `1d` desteklenir; `1wk` 422 döner ve frontend'de desteklenmiyor olarak gösterilir.
  - Yeni migration yoktur: mevcut `ai_reports` tablosu yeterli bulundu; `snapshot_hash`, `pack_version` ve `report_schema_version` JSON kolonlarında taşınır. AI servisi piyasa verisi provider'ını çağırmaz, sync tetiklemez ve OHLCV kayıtlarını değiştirmez.

## D-010: M5 SQLite Yedekleme Aracı ve Uçları
- **Durum:** Onaylandı (M5 uygulaması).
- **Karar:**
  - Yedekleme, stdlib `sqlite3` online backup API (`Connection.backup()`) ile tutarlı snapshot alır; uygulama durdurulmadan çalışır. Her yedek `PRAGMA integrity_check` ile doğrulanır; `ok` değilse yedek dosyası silinir ve hata döner.
  - Yedekler veritabanı dosyasının yanındaki `backups/` dizinine `marketscope-YYYYMMDD-HHMMSS.db` adıyla yazılır. Kullanıcı dosya yolu seçemez (path traversal yüzeyi yok).
  - Üç giriş noktası aynı servisi kullanır: `app.db.backup.create_backup()` (servis), `python -m app.db.backup` (CLI, JSON özet basar) ve `POST /api/db/backup` (201) + `GET /api/db/backups` (liste, bütünlük sonuçları dahil). Bellek içi veya SQLite dışı `DATABASE_URL` 422 ile reddedilir.
  - Geri yükleme, yedek dosyasının veritabanı dosyasıyla değiştirilmesiyle yapılır (uygulama kapalıyken); doğrulama, geri yüklenen dosyada `PRAGMA integrity_check = ok` ve tablo sayıları kontrolüyle test edilir.
  - Yedek dosyaları veritabanının tam kopyasıdır (barlar, rapor snapshot'ları); veritabanı dosyasıyla aynı hassasiyetle saklanmalıdır. API anahtarı veritabanında tutulmaz. `backups/` dizini Git dışında tutulur.

## D-011: Gemini Interactions API'ye Geçiş ve Güvenli Tanılama Loglaması
- **Durum:** Onaylandı (M4 sonrası düzeltme; D-009'un provider taşıması güncellenir, şema/doğrulama/reuse davranışları aynı kalır).
- **Karar:**
  - `gemini-4-hydrogen` için resmi dokümantasyon (AI Studio get-started) **Interactions API**'yi (`client.aio.interactions.create`, `store=False`, `response_format={type:text, mime_type:application/json, schema:<json_schema>}`, `generation_config={temperature, max_output_tokens}`) gösteriyor. Klasik `models.generate_content` bu modelde ~0,6 sn içinde 502 ile reddedildi (ilk gerçek çağrı kanıtı); provider bu nedenle Interactions API'ye taşındı. Çıktı `interaction.output_text` içindeki JSON'dan okunur; `status != completed` geçersiz çıktı sayılır; token sayıları `usage.total_input_tokens/total_output_tokens` alanlarından alınır.
  - Provider hataları backend loguna yalnızca güvenli tanılama alanlarıyla yazılır: `error_class`, `http_code`, `provider_status`, `request_id` (yoksa `unknown`). Hata mesajı, response gövdesi, başlıklar (istek kimliği dışında) ve API anahtarı loglanmaz; loglama hatası asıl hatayı maskelemez. API kullanıcı mesajları değişmez.

## D-012: Ücretsiz Kota için `gemini-2.5-flash` + GenerateContent API'sine Dönüş
- **Durum:** Onaylandı (kullanıcı kararı; D-011'deki Interactions taşıması yalnızca `gemini-4-hydrogen` için geçerliydi ve gerçek çağrılarda 503 verdi).
- **Karar:**
  - Varsayılan hedef model `gemini-2.5-flash` (ücretsiz kota); provider, bu model için resmi olarak desteklenen **GenerateContent API**'sini (`client.aio.models.generate_content` + `GenerateContentConfig(response_schema=<Pydantic sınıfı>, response_mime_type="application/json")`) kullanır. Model adı yine `GEMINI_MODEL` env'inden okunur; kodda sabitlenmez.
  - Ücretli özellik kullanılmaz: araç/grounding/thinking gibi ek özellikler yapılandırılmaz; tek seferlik stateless çağrı ve açık `attempts=1` retry politikası korunur.
  - Token kullanımı (varsa) ve gecikme, mevcut `input_snapshot_json.token_usage` alanına kaydedilir; şema/migration değişmez. Hash/reuse/arşiv/doğrulama davranışları aynen korunur.

## D-013: Resmî Dokümana Göre Interactions API + Structured Output ve Gerçek Üretim Doğrulaması
- **Durum:** Onaylandı (gerçek Gemini çağrısı kullanıcı anahtarıyla doğrulandı; D-012'nin `gemini-2.5-flash` + GenerateContent kararı geçersizleşti).
- **Karar:**
  - Resmî AI Studio dokümanı (`/docs/get-started`, `/docs/structured-output`, `/docs/text-generation`, `/docs/whats-new-gemini-4-hydrogen`) güncel varsayılan olarak **Interactions API**'yi (`client.aio.interactions.create`, `store=False`, `response_format={type:text, mime_type:application/json, schema:<json_schema>}`) ve örnek model olarak `gemini-4-hydrogen`'ı gösteriyor; `generateContent` legacy kabul ediliyor. Provider bu nedenle Interactions API'ye geçirildi; model adı yine `GEMINI_MODEL` env'inden okunur.
  - Structured output şeması `AIReportDraft.model_json_schema()`'dan üretilir; Pydantic `extra="forbid"` kaynaklı `additionalProperties` / `additional_properties` anahtarları transport şemasından özyinelemeli ayıklanır (aksi halde API 400 `INVALID_ARGUMENT` döner). Pydantic doğrulaması sunucu tarafında strict kalır.
  - Gemini 4 Hydrogen varsayılan `high` thinking kullanır ve thinking token'ları `max_output_tokens` içinde sayılır; bu sınırlı yapılandırılmış çıkarım görevi için `generation_config={thinking_level: "low", max_output_tokens: 8192}` gönderilir. Gemini 4 sampling parametrelerini (`temperature`/`top_p`/`top_k`) yok saydığından bu alanlar gönderilmez; retry açıkça `attempts=1`'dir.
  - `gemini-2.5-flash` ve `gemini-2.5-flash-lite` yeni kullanıcılar için 404 ("no longer available to new users") döndü. `gemini-4-hydrogen` gerçek çağrılarda hem Interactions hem GenerateContent'te sağlayıcı tarafında 503 "high demand" verdi (istek biçimi hatası değil). Bu nedenle kodda model sabitlenmedi; gerçek üretim doğrulaması API'nin önerdiği `gemini-3.5-flash-lite` ile yapıldı ve yerel `.env` (git dışı) içinde `GEMINI_MODEL=gemini-3.5-flash-lite` olarak bırakıldı. Hydrogen sağlayıcıda tekrar açıldığında yalnızca `GEMINI_MODEL=gemini-4-hydrogen` yapmak yeterlidir.
  - Gerçek uçtan uca doğrulama: `POST /api/instruments/9/ai-reports {"timeframe":"1d"}` → HTTP 201, 11,65 sn; `ai_reports` id=1, `model_name=gemini-3.5-flash-lite`, `as_of_bar_date=2026-12-14`; `input_snapshot_json.token_usage={input_tokens:1541, output_tokens:1174, latency_ms:11537}`; aynı istek tekrarında HTTP 200 + `reused:true` (28 ms), yeni DB satırı/provider çağrısı yok. Destek/direnç seviyeleri snapshot ile birebir eşleşti; rapor Türkçe ve yatırım tavsiyesi/garanti ifadesi içermiyor; backend logunda API anahtarı yok. Tarayıcıda AAPL raporu açıldı, konsol hatası/başarısız ağ isteği yok (48 istek).
  - Snapshot hash, reuse anahtarı, arşiv, DB şeması, M2 hesaplamaları, Türkçe Markdown ve doğrulama kuralları değişmedi; migration yok.

## D-014: Thinking Seviyesi ve Token Bütçesinin Yapılandırılabilir Yapılması
- **Durum:** Onaylandı (kullanıcı kararı: Google AI Plus üyeliği ve artırılmış kota ile `low` yerine daha makul bir thinking seviyesi).
- **Karar:**
  - Sabit `_THINKING_LEVEL = "low"` kaldırıldı; provider `thinking_level` ve isteğe bağlı `max_output_tokens` alır. Varsayılanlar `medium` ve `12288`'dir; `GEMINI_THINKING_LEVEL` (`minimal|low|medium|high|xhigh`) ve `GEMINI_MAX_OUTPUT_TOKENS` (`1024–65536`) env değişkenleriyle yönetilir ve `.env.example` içinde belgelenir.
  - Thinking token'ları Gemini 4'te `max_output_tokens` içinden sayıldığı için bütçe 8192'den 12288'e çıkarıldı; geçersiz thinking seviyesi hem Settings doğrulamasında hem provider sınırında reddedilir.
  - Gerçek doğrulama (`force=true`, AAPL `1d`, `gemini-3.5-flash-lite`): `medium` thinking ile HTTP 201, 13,56 sn, `token_usage={input_tokens:1541, output_tokens:1116, latency_ms:13561}`; yeni rapor id=2 daha isabetli bir ifadeyle (fiyat Bollinger alt bandının altında) üretildi ve tüm doğrulamalardan geçti. `low` raporu id=1 arşivde korunur; kuvvet uygulanmamış tekrar isteği en güncel eşleşen raporu (id=2) 200 + `reused:true` ile döndürdü.
  - Reuse anahtarı/snapshot hash/arşiv/DB şeması değişmedi; env değişikliği sonrası farklı bir thinking seviyesiyle yeni rapor istenirse arayüzdeki "Zorla yeniden üret" (`force=true`) kullanılır.

## D-015: M6 Çoklu Enstrüman ve Provider-Native Timeframe Desteği
- **Durum:** Onaylandı (M6 uygulaması; 4h/resampling kesinlikle yok).
- **Karar:**
  - Desteklenen timeframe'ler merkezi `app/timeframes.py` registry'sinde tanımlanır: `1m, 2m, 5m, 15m, 30m, 1h, 90m, 1d, 5d, 1wk, 1mo, 3mo`. Her biri provider'ın doğrudan interval'idir (`1h` → Yahoo `1h`); hiçbir timeframe başka timeframe'den resample/aggregate edilmez. `4h` desteklenmez ve API'de 422 döner. Gerçek provider testleriyle doğrulanan interval'ler AAPL/SPY/`VWCE.DE` üzerinde 12/12 çalıştı; kullanılmayan interval frontend'de gösterilmez (frontend seçenekleri yalnız saklı barı olan timeframe'lerden gelir).
  - DB (`0004_multi_timeframe_bars`): `ohlcv_bars.bar_timestamp` (String 40) PK bileşenidir; mevcut `1d/1wk` satırları `bar_date` ISO string'iyle backfill edilir (anahtarlar değişmez), intraday satırlar provider-local tz-aware ISO timestamp taşır (offset korunur, UTC/local kayması yok). `sync_states`'e `last_bar_timestamp` eklendi ve her iki tablonun timeframe CHECK'i genişletildi. `ai_reports` CHECK'i (`1d,1wk`) ve Gemini akışı değişmedi; AI yalnız `1d` destekler (M7 konusu).
  - Her timeframe'in kendi geçmişi ve `SyncState`'i vardır. Varsayılan provider periyotları: `1d=5y`, `1wk=10y` (M1 davranışı korunur), diğerleri `max`. Intraday geçmiş sınırı sabitle kodlanmaz; provider'ın döndürdüğü ilk bar gerçek sınırdır (örn. AAPL `1m` 2026-12-07'den, `1h` 2024-12-16'dan itibaren). Incremental `start` provider sınırından eskiyse provider `period`'a fallback yapılır.
  - Tamamlanmamış mum: intraday'de `bar_start + süre <= şimdi(UTC)`; takvim barlarında exchange-local cari dönem bitene kadar tamamlanmamış sayılır (muhafazakâr). Chart tüm saklı barları `is_complete` bayraklarıyla gösterir; teknik analiz snapshot'ı ve Gemini girdisi **yalnız tamamlanmış barları** kullanır (`bar_scope=complete_bars_only`, `excluded_incomplete_bars`, `last_bar_complete` additive metadata). Normal (tamamlanmış) günlük durumda Gemini payload'ı bayt-bayt aynıdır; metadata yalnız dışlanan bar varsa eklenir.
  - Haftalık retiming (M1): Yahoo haftalık barı aynı haftanın son gerçek işlem gününe tarihlenir; cari hafta içinde tarih her gün ilerlediği için aynı ISO haftanın eski retime kopyası sync'te silinir (tek provider haftası = tek satır). Değerler provider'dan aynen alınır.
  - Büyük intraday setleri SQLite değişken sınırına takılmaması için 80'arlı chunk'larla upsert edilir.
  - Enstrüman doğrulama: düz ABD sembolleri (SMH, SPY, QQQ, NVDA, AAPL, MSFT) metadata (currency/exchange/timezone) + tarihsel örnekle `verify_mapping` üzerinden doğrulandı ve kullanıcı DB'sinde `1d/1wk` (AAPL ayrıca `1h`) senkronize edildi. Düz Avrupa sembolleri (VWRA, VUAA, CSPX, VWCE) Yahoo'da tanınmıyor; adaylar `VWRA.L/VUAA.L/CSPX.L/VWCE.DE` metadata+geçmişle eşleşti ancak **kullanıcı DB'sinde uygulanmadı** (alternatif sembol otomatik kabul edilmez); yalnız izole test DB'sinde `VWCE.DE` doğrulama+sync kanıtı üretildi. Avrupa adaylarının uygulanması kullanıcı kararına bırakıldı.
  - Frontend: timeframe seçenekleri `GET /instruments/{id}/timeframes` API'sinden gelir; intraday grafik Lightweight Charts'a epoch saniye (UTCTimestamp) ile basılır ve eksen/crosshair exchange timezone'unda formatlanır. Son fiyat etiketi intraday'de "Son fiyat", takvimde "Son veri kapanışı"dır.

---

## D-016: Bar Tamamlanma Kurallarının Seans Kapanışına Göre İnceltilmesi
- **Durum:** Onaylandı (M6 final denetimi sonrası, 2026-12-17; D-018 ile seans takvimi/grace period ve tatil kuralları yönünde inceltildi).
- **Karar:**
  - Bilinen exchange timezone'ları için düzenli seans kapanışına göre tamamlama: `America/New_York` 16:00, `Europe/London` 16:30, `Europe/Berlin` 17:30 (`app/timeframes.py` `_MARKET_CLOSE_BY_ZONE`). Bilinmeyen zone'larda D-015'teki muhafazakâr takvim rollover kuralı korunur.
  - `1d`: bugünün barı seans kapanışında tamamlanmış sayılır (ertesi güne beklemez). `1wk`: ISO haftanın Cuma günü kapanışında (veya hafta sonunda) tamamlanır. `1mo`/`3mo`: dönemin son takvim gününün kapanışında tamamlanır. `5d` mevcut kuralıyla kalır (Yahoo 5d gruplama semantiği ayrıca doğrulanmadı).
  - Intraday: bar süresi hesabı seans kapanışıyla sınırlanır; örn. Yahoo'nun 15:30 etiketli son `1h` barı (15:30-16:00'ı kapsar) 16:00 kapanışında tamamlanır, bir saat sonraya sarkmaz. Erken kapanış günleri (örn. 13:00) için varsayım düzenli kapanıştır; sapma ≤30 dk muhafazakâr yönde kalır.
  - `bar_is_complete` sözleşmesi: naive `now` UTC sayılır (üretim saati `utc_now_naive`); normalization artık naive intraday `bar_timestamp`'i reddeder (tz-aware zorunlu).

---

## D-017: M6.1 Avrupa ETF Yahoo Mapping Doğrulaması ve İlk Senkronizasyon
- **Durum:** Onaylandı (2026-12-17; kullanıcı onayıyla M6.1 kapsamı).
- **Karar:**
  - Kanonik enstrüman sembolleri değişmez (`VWRA`, `VUAA`, `CSPX`, `VWCE`); Yahoo eşlemeleri sağlayıcı mapping'inde ayrı tutulur: `VWRA.L`, `VUAA.L`, `CSPX.L`, `VWCE.DE`. Seed tanımları explicit `provider_symbol` taşır; idempotent seed doğrulanmış mapping'in sembolünü ezmez, yalnız doğrulanmamış eski adayı düzeltir.
  - `verify_mapping` metadata'yı isim, exchange, currency ve timezone ile kontrol eder; isimde beklenen ürün/share-class token'larının tamamı aranır (`Acc` ↔ `Accumulation`; çelişen share class reddedilir). Metadata eksik/uyumsuzsa veya tarihsel OHLCV örneği boş/geçersizse mapping doğrulanmış sayılmaz; doğrulanmamış mapping sync'e açılmaz.
  - Gerçek Yahoo kanıtı (2026-12-17): `VWRA.L` USD/LSE/Europe/London, 1d 1261/1h 4532/1wk 387 provider barı; `VUAA.L` USD/LSE, 1d 1261/1h 4532/1wk 397; `CSPX.L` USD/LSE, 1d 1260/1h 4532/1wk 522; `VWCE.DE` EUR/XETRA/Europe/Berlin, 1d 1273/1h 4544/1wk 386. İsim/exchange/currency/timezone eşleşmeleri metadata ile doğrulandı.
  - **ISIN sınırı:** Yahoo metadata'sında ISIN alanı yoktur; bu nedenle ISIN seviyesinde doğrulama iddia edilmez. Doğrulama isim + borsa + para birimi + timezone + tarihsel OHLCV kanıtına dayanır.
  - İlk senkronizasyon yalnız doğrulanmış dört ETF için `1h`, `1d`, `1wk` timeframe'lerinde yapıldı; incremental sync davranışı korunur. Provider'ın tekil hatalı OHLCV satırları (D-018 veri kalitesi politikası) raporlanarak atlandı.
  - Başarısız doğrulama mapping'i `is_verified=false` bırakır ve senkronizasyon engellenir; kullanıcı DB'si değiştirilmeden önce `app.db.backup` ile yedek alınır ve `integrity_check` doğrulanır.

---

## D-018: Seans Takvimi Tabanlı Günlük Tamamlanma, Grace Period ve Veri Kalitesi
- **Durum:** Onaylandı (2026-12-17; D-016'nın timezone-only kapanış yaklaşımını değiştirir).
- **Karar:**
  - Günlük bar tamamlanması exchange'e göre `ExchangeSession` kaydına dayanır (timezone'dan kapanış tahmini yapılmaz): ABD (NASDAQ/NYSE/NYSE Arca vb.) `America/New_York` 16:00, LSE `Europe/London` 16:30, XETRA `Europe/Berlin` 17:30. Seans kapanışına `DAILY_CLOSE_GRACE = 30 dakika` eklenir; günlük bar ancak kapanış + grace sonrasında tamamlanmış olur. Erken kapanış/özel tatiller bu statik takvimde kapsanmaz; muhafazakâr yönde sapma kabul edilir.
  - Hafta sonu ve resmî tatillerde önceki işlem gününün barı tamamlanmış kalır; tatil günleri için yeni bar beklenmez. Tatil kuralları sabit listelerle (ABD federal/Good Friday/Juneteenth ≥2022; İngiltere bank holidays; Almanya Jan 1, Good Friday, Easter Monday, May 1, Dec 24/25/26/31) ele alınır. 2022 İngiltere Jubilee/funeral ve 2023 coronation gibi tek seferlik kapanışlar ile yarım günler kapsanmaz.
  - Bilinmeyen/eksik exchange için güvenli muhafazakâr fallback: exchange-local takvim gününe geçilmeden günlük bar tamamlanmış sayılmaz; timezone-only seans kapanışı kullanılmaz. Intraday barlarda bilinen seans için yalnız son seans barının süresi seans kapanışında kesilir; grace uygulanmaz. `1wk` Cuma/seans sonu, `1mo`/`3mo` dönem sonu davranışı korunur.
  - Frontend ve API aynı backend `bar_is_complete` sonucunu taşır: grafik tüm saklı barları gösterir, tamamlanmamış bar uyarısı ve analiz/AI'nın yalnız tamamlanmış barları kullandığı bilgisi korunur.
  - **Sağlayıcı veri kalitesi:** `normalize_bars` varsayılan olarak tek bir hatalı barı bile reddeder (mapping doğrulaması ve doğrulama testleri dahil). Sync, sağlayıcının tekil geçmiş hatalarını (Yahoo'da görülen `High < Open/Close` veya `Low > Open/Close` satırları) sessizce kabul etmez: en fazla 25 malformed barı kimliğiyle loglayarak atlar, `SyncState.data_delay_note` alanına atlanan bar sayısını yazar ve hiç geçerli bar kalmazsa veya sınır aşılırsa sync'i hata olarak kaydeder. Doğrulanan gerçek Yahoo sync'lerinde VWRA 1d/1wk (4/6), VUAA 1d/1wk (3/10), CSPX 1d/1wk (2/2) satır atlandı; VWCE ve tüm 1h serileri temizdi.

---

## D-019: M4.1 Çok Vadeli, Yatırımcı Odaklı AI Rapor Mimarisi
- **Durum:** Onaylandı (M4.1; M4/M5 mimari sınırları ve eski rapor okunabilirliği korunur).
- **Karar:**
  - **Kapsam ve vadeler:** Rapor yalnızca teknik analiz yorumudur; temel analiz, değerleme, ETF bileşenleri, makro ve haber kapsam dışıdır. Kısa vade günlük `1d`, orta ve uzun vade ise yeterli geçmişi olan haftalık `1wk` snapshot'ından değerlendirilir. İki timeframe ayrı analiz edilir, göstergeler birbirine karıştırılmaz; `4h` veya yeni bir resampling/aggregation yoktur. Haftalık veri yoksa/yetersizse günlükten haftalık değer türetilmez, ilgili vade `insufficient_data` olur ve uzun vadede "yeterli tarihsel veri bulunmuyor" ifadesi doğrulanır. API isteğindeki `timeframe` alanı `"1d"` kalır; `1wk` isteği 422 döner.
  - **Girdi payload'ı:** `daily_analysis`, `weekly_analysis` (varsa), `instrument_metadata`, `data_freshness`, `analysis_context` alanları eklenir; `generated_at` yerine yalnızca rapor tarihi (gün) payload'a girer. Backend deterministik olarak son tamamlanmış kapanış/tarih, veri yaşı, timeframe yeterlilik durumları, destek/direnç `distance_pct`, fiyatın SMA20/50/200 ve EMA12/26/50'ye yüzde uzaklığı, MACD histogram yönü/değişimi, RSI bölgesi, trend sınıflandırma boolean girdileri, veri boşluğu/stale/eksik bar uyarılarını hesaplar. Tamamlanmamış barlar M6 kurallarına göre dışlanır.
  - **Rapor şeması (`2.0.0`) ve doğrulama:** Gemini yapılandırılmış çıktısı `executive_summary`, `overall_technical_outlook`, `time_horizon_analysis` (`short_term`, `medium_term`, `long_term`; her biri outlook/ne görüyoruz/yatırımcı anlamı/neyi değiştirir), `indicator_interpretation`, `support_resistance_analysis`, `scenarios` (`bullish`/`base`/`bearish`), `watchlist` (en fazla 5) ve `data_quality`/`limitations` alanlarından oluşur. Outlook değerleri `positive|neutral|negative|insufficient_data`'dır. Orta vadede kısa vadeli zayıflığın normal düzeltme mi trend bozulması mı olduğu açıkça değerlendirilir; base senaryosu veriyle tutarlı olmalıdır ve varsayılan nötr seçilemez. Backend Pydantic şeması + anlamsal doğrulama fiyat/tarih/yüzde/gösterge/S-R/seviye tutarlılığını, vade yeterliliği ifadelerini, senaryo seviye uyumunu ve tavsiye/garanti/olasılık/hacim teyidi gibi yasaklı ifadeleri denetler; Gemini Markdown üretmez, Markdown backend'de deterministik render edilir.
  - **Sürümleme, cache ve eski raporlar:** `REPORT_SCHEMA_VERSION=2.0.0`, `INPUT_PACK_VERSION=2.0.0`, `PROMPT_VERSION="m4.1-report-v4"` tanımlıdır; hash günlük snapshot, haftalık snapshot, prompt/şema/pack sürümü, provider/model ve ilgili analiz yapılandırması değişince değişir, aynı girdide reuse korunur. Eski v1 (`1.0.0`) raporlar `LegacyAIReport*` şemaları, legacy Markdown renderer'ı ve frontend'deki "Eski rapor biçimi (v1.0.0)" yoluyla okunabilir kalır; hiçbir eski rapor silinmez.
  - **Frontend:** Yeni yapı için yönetici özeti önce görünen, kısa/orta/uzun vade kartları görsel olarak ayrılmış, senaryoların farklı kartlarda gösterildiği, destek/direnç seviyeleri ve işaretli yüzde uzaklıkların, veri tarihi/rapor üretim tarihi ve stale/eksik veri uyarılarının görünür olduğu, göstergelerin katlanabilir listelendiği v2 panel uygulanır; mevcut tasarım sistemi dışında yeni UI kütüphanesi eklenmez.

---

## D-020: M7 Watchlist ve Yatırımcı Paneli Mimarisi
- **Durum:** Onaylandı (M7; M1–M6 ve M4.1 sözleşmeleri korunur).
- **Karar:**
  - **Veri modeli ve migration:** Yeni migration/tablo eklenmez; mevcut `watchlist_items` tablosu (`id`, benzersiz `instrument_id` FK `ON DELETE RESTRICT`, `sort_order`, `created_at`) yeterlidir. Watchlist'ten çıkarma yalnız `watchlist_items` satırını siler; `instruments`, OHLCV barları, sync state ve AI raporları korunur. Aynı enstrüman ikinci kez eklenemez (409); ekleme mevcut en büyük `sort_order + 1` ile sona eklenir.
  - **Watchlist API sözleşmesi:** `GET /api/watchlist`, `POST /api/watchlist` (`instrument_id`), `DELETE /api/watchlist/{instrument_id}` (204), `PATCH /api/watchlist/reorder` (atomik; eksik/fazla/tekrarlı ID veya negatif sıra reddedilir) ve `GET /api/watchlist/search?q=` (sembol/isim araması, LIKE joker kaçışı, `is_in_watchlist` bayrağı). Arama ucu `/api/watchlist/{instrument_id}` DELETE rotasından önce tanımlıdır.
  - **Toplu dashboard ucu:** `GET /api/dashboard` tek istekte özet + tüm izleme listesini döner; provider veya Gemini çağırmaz. Sorgular toplu yapılır (sabit 5 SELECT; enstrüman başına ek sorgu yok) ve günlük `1d` + haftalık `1wk` snapshot'ları `TechnicalAnalysisService.snapshot_from_rows` ile M6 tamamlanmış bar kurallarını koruyarak hesaplanır. Trend sınıflandırması backend'de deterministiktir (`classify_trend`); frontend indikatör/S-R hesabı yapmaz.
  - **Tazelik ve veri kalitesi:** Enstrüman başına günlük/haftalık durum `error` (saklı bar geçersiz), `missing` (tamamlanmış snapshot barı yok), `stale` (günlük >5 gün / haftalık >14 gün), `partial` (snapshot yeterliliği `sufficient` değil) veya `current` olur. `stale_or_missing_count` günlük veya haftalık durumu `stale`/`missing` olan enstrümanları sayar; `data_issues_count` herhangi bir uyarısı olan enstrümanları sayar. Uyarılar kodlanmış mesajlarla döner.
  - **Sync sözleşmesi:** Tek enstrüman sync'i mevcut `POST /api/instruments/{id}/sync?timeframe=&refresh=` ucu üzerinden kalır. Toplu sync `POST /api/dashboard/sync` gövdesi `{timeframe: "1d" | "1wk", instrument_ids?: number[]}` ile çalışır; ID'ler tekilleştirilir, en fazla izleme listesi kapsamı işlenir, mevcut sync servisi sıralı olarak `refresh=true` ile çağrılır, her enstrüman için başarı/hata ayrı döner ve bir enstrümanın hatası diğerlerini durdurmaz. Frontend tek ve toplu sync'te `1d` ardından `1wk` çağırır ve ardından dashboard/chart/timeframe cache'lerini geçersiz kılar. Sync veya dashboard açılışı AI raporu üretmez; AI raporu yalnız kullanıcı manuel istediğinde `POST /api/instruments/{id}/ai-reports` ile oluşturulur.
  - **AI rapor metaları:** Enstrüman başına en güncel rapor ile tüm panelin en güncel raporu ayrı tutulur; v1 (`1.0.0`) ve v2 (`2.0.0`) raporlar `schema_version`, `is_legacy`, başlık (v1 için geriye dönük başlık türetimi), tarih, timeframe ve model/provider bilgisiyle sunulur. Boş durum arayüzde açıkça gösterilir.
  - **Frontend mimarisi:** Yeni router veya UI kütüphanesi eklenmez; History API (`pushState`/`replaceState`/`popstate`) ile `/` Yatırımcı Paneli, `/instrument/:id` mevcut grafik çalışma alanıdır. Panel tek `GET /api/dashboard` çağrısıyla yüklenir; arama/filtre/sıralama istemci tarafında yapılır (null değerler sonda). Yukarı/aşağı sıralama yalnız kanonik sunucu sırası görüntülenirken (sıralama yok, filtre/arama yok) etkindir. Kaldırma onay ister ve verinin silinmediğini belirtir. Detay rotası M6'nın 12 provider-native timeframe'ini ve tamamlanmamış bar davranışını değiştirmeden korur; panele dönüş butonu sağlar.

---

## D-021: M8 Portföy Defteri, Ağırlıklı Ortalama Maliyet ve Çok Para Birimli Değerleme Mimarisi
- **Durum:** Onaylandı (M8; kullanıcı onayıyla uygulandı, commit/push edildi; migration kullanıcı DB'sine uygulanmadı).
- **Karar:**
  - **Veri modeli ve migration (`0005_portfolio_ledger`, `0004_multi_timeframe_bars` sonrası):** Eklemeli beş tablo: `portfolio_accounts`, `portfolio_transactions`, `manual_assets`, `manual_asset_valuations`, `fx_rates`. Tüm parasal/miktar alanları `Decimal` olarak hesaplanır ve `ScaledDecimal` TypeDecorator ile ölçekli `BigInteger` olarak saklanır (para/miktar/fiyat 8 ondalık, FX kuru 10 ondalık). FK'ler `ON DELETE RESTRICT`; hesap silme işlem/transfer bağlantısı varsa reddedilir. Migration yalnız eklemelidir ve geçici test DB'sinde `0004 → 0005 → 0004 → 0005` turu ile mevcut `instruments` satırının korunduğu doğrulanmıştır. **Kullanıcı DB'sine uygulama öncesi zorunlu adım:** backend durdurulur, `sqlite3.Connection.backup()` (veya `app.db.backup` aracı) ile `backend/data/backups/` altına yedek alınır, `PRAGMA integrity_check` `ok` doğrulanır, ardından `uv run alembic upgrade head` çalıştırılır. Geri alma: `uv run alembic downgrade 0004_multi_timeframe_bars` (yalnız M8 tablolarını düşürür) veya yedek dosyadan geri yükleme; her iki durumda da `PRAGMA integrity_check` yeniden doğrulanır. Kullanıcı DB'si bu çalışmada değiştirilmedi.
  - **Hesap ve nakit:** Her hesabın tek para birimi (`TRY`/`USD`/`EUR`) ve türü (`broker`/`bank`/`crypto`/`manual`/`other`) vardır; ad büyük/küçük harf duyarsız benzersizdir. Nakit, işlem defterinden türetilir (başlangıç bakiyesi yoktur); negatif nakit engellenmez ancak arayüzde ve hesaplamada görünür kalır. `TRANSFER` tek satırdır (kaynak hesap → `transfer_account_id` hedef hesap); portföy toplamına etkisi net sıfırdır, gelir/gider olarak sayılmaz. Farklı para birimli transferde işlem anı kuru zorunludur (`1 kaynak = ? hedef`); aynı para biriminde kur 1'dir.
  - **İşlem türleri ve doğrulama:** `BUY`, `SELL`, `DEPOSIT`, `WITHDRAWAL`, `FEE`, `DIVIDEND`, `TRANSFER`. Miktar ve birim fiyat pozitif, ücret negatif olamaz; SELL miktarı kronolojik defterde mevcut pozisyonu aşamaz; varlık işlemlerinde para birimi varlığın para birimiyle, nakit işlemlerinde hesabın para birimiyle uyumludur; geçmiş tarihli işlemler kabul edilir ve defter `(executed_at, id)` sırasıyla baştan oynatılır. Ekleme, düzenleme ve silme sonrası tüm defter yeniden doğrulanır ve pozisyon/nakit/maliyet/K/Z yeniden hesaplanır; geçersiz kılacak düzenleme/silme 409/422 ile reddedilir. Mükerrer koruma: hizmet katmanında işlem alanlarından hesaplanan SHA-256 parmak izi; DB'de benzersiz kısıt değil normal index vardır, mevcut parmak izi `allow_duplicate=true` açık onayı olmadan 409 döner.
  - **Maliyet yöntemi (ağırlıklı ortalama maliyet):** Alışta `(mevcut_miktar × ortalama_maliyet + alınan_miktar × fiyat + alış_ücreti) / (mevcut_miktar + alınan_miktar)`; alış ücretleri maliyete eklenir. Satışta ortalama maliyet değişmez; gerçekleşmiş K/Z = `satılan_miktar × (satış_fiyatı − ortalama_maliyet) − satış_ücreti`. Alış ortalama kuru (`avg_cost_fx`), alışların ağırlıklı ortalamasıdır. Pozisyonun gerçekleşmemiş K/Z'si fiyat etkisi (`qty × (güncel_fiyat − avg_cost)`) ve kur etkisi (`qty × avg_cost × (güncel_kur − avg_cost_fx)`) olarak ayrıştırılır; gerçekleşmiş K/Z de satış kuruyla fiyat ve kur etkisine ayrılır. Temettü geliri ve ücretler ayrı izlenir.
  - **Çok para birimli model ve eksik veri:** İşlem kaydı işlem anındaki para birimini ve kurunu (`fx_rate`, varlık işlemlerinde 1 birim işlem para birimi = kaç hesap para birimi; farklı para birimli işlemde açıkça zorunlu) ayrı saklar; geçmiş işlem kurları sonraki güncel kurlarla asla değiştirilmez. Güncel değerleme kurları `fx_rates` tablosunda tarihe göre en güncel kayıttan okunur; manuel girilebilir veya `fetch_bars("USDTRY=X"/"EURTRY=X"/"EURUSD=X", "1d")` ile iyi çaba (best-effort) güncellenebilir. Eksik kur/fiyat asla tahmin edilmez: ilgili değer `null` döner ve `missing_fx` / `missing_price` uyarısı ile ilgili toplam hesaplanamaz gösterilir. Görüntüleme para birimi seçilebilir; varlık orijinal para birimi tutarları ayrıca gösterilir, maliyet tabanı işlem anı hesap para birimi maliyetinin güncel hesap→görüntüleme kuruyla çevrilmesiyle sunulur.
  - **Enstrüman ve manuel varlık fiyatı:** Enstrüman güncel fiyatı, ilgili `1d` barın en son **tamamlanmış** kapanışıdır (`bar_is_complete`); manuel varlığın (altın, PPF vb.) güncel fiyatı en son tarihli değerlemedir. Manuel varlıklar piyasa verisi sağlayıcısına zorlanmaz/senkronize edilmez; değerleme geçmişi yalnız ekleme yapılarak büyür (`POST`), eski değerlemelerin üzerine yazılmaz ve silinmez; kaynak açıkça `manual`'dır.
  - **API sözleşmesi:** `/api/portfolio` altında `GET ""` (görüntüleme para birimi parametresiyle özet + hesaplar + pozisyonlar + varlık/para birimi dağılımı + kurlar), hesaplar CRUD, işlemler GET/POST/PUT/DELETE (`allow_duplicate`), manuel varlıklar CRUD + değerlemeler GET/POST, kurlar GET/POST ve `POST /api/portfolio/fx-rates/refresh`. Pydantic yanıtlarında hesaplanan `Decimal` değerler JSON taşımasında kontrollü `float`'a serileştirilir; iş mantığı servis katmanındadır. API rotaları ince kalır.
  - **Frontend:** Ayrı `/portfolio` sayfası ve başlık gezinmesi eklenir; M7 dashboard rotası/tasarımı korunur. Sayfa görüntüleme para birimi seçimi, özet kartları (toplam değer, toplam maliyet, gerçekleşmemiş/gerçekleşmiş K/Z ve fiyat/kur ayrımı, nakit/temettü/ücret, eksik veri sayıları), varlık ve para birimi dağılım çubukları, pozisyon tablosu (orijinal ve görüntüleme tutarları, uyarılar), hesap yönetimi, işlem defteri ekleme/düzenleme/silme, manuel varlık ve salt-eklemeli değerleme geçmişi, döviz kuru yönetimi/piyasadan güncelleme içerir. Tüm yükleme/boş/eksik kur/eksik fiyat/API hata durumları Türkçe; pozitif/negatif K/Z renk ve işaretle ayrı; tutar/yüzde formatları `tr-TR` ile.
  - **Bilinen sınırlamalar:** Açığa satış yoktur (SELL mevcut pozisyonla sınırlı); negatif nakit engellenmez, uyarı olarak görünür; temettü tek satırlık nakit tutardır ve stopaj/vergi hesaplanmaz; kur güncellemesi sağlayıcı verisine bağlı iyi çabadır ve sağlayıcı hatasında manuel kur gerekir; M1/D-001 gereği fiyatlar ham (split/dividend düzeltmesiz) olduğundan kurumsal işlemlerde maliyet düzeltmesi otomatik yapılmaz; portföy işlemleri piyasa senkronizasyonunu veya AI raporunu tetiklemez; tek kullanıcı yerel kullanım hedeflenir.

---

## Açık Teknik Kararlar (`OPEN QUESTION`)
Aşağıdaki detaylar M0–M4 arasında ilgili aşamaya girmeden netleştirilecektir:
1. **O-001 (M1 — Split Politikası):** `yfinance` `auto_adjust=False` kullanıldığında geçmiş split'ler nedeniyle grafikte kopukluk olursa, sadece bilgilendirme/yeniden senkronizasyon mu yapılacağı yoksa ayrı split faktörü uygulanıp uygulanmayacağı (`PENDING VALIDATION`: M1 sağlayıcı testi sonrası kesinleşecek).
2. **O-002 (M1 — Sağlayıcı Rate-Limit & Cooldown):** Manuel yenileme butonu için minimum bekleme süresi (varsayım: enstrüman başına 30–60 sn cooldown).
3. **O-003 (M2 — Varsayılan İndikatör ve D/D Parametreleri):** **Kapatıldı** — bkz. [D-007](#d-007-m2-teknik-analiz-motoru-yöntemleri). EMA20 kapsam dışı bırakıldı; EMA serisi 12/26/50'dir.
4. **O-004 (M4 — Gemini Varsayılan Modeli ve Rapor JSON Şeması):** **Kapatıldı** — bkz. [D-009](#d-009-m4-gemini-ai-rapor-üretimi-doğrulama-ve-arşiv). Model adı `GEMINI_MODEL` env'i üzerinden yönetilir (`.env.example` önerisi `gemini-4-hydrogen`); SDK 3.9.0 API yüzeyi yerelde doğrulandı, gerçek model çağrısı kullanıcının kendi anahtarıyla ilk üretimde doğrulanacaktır.
