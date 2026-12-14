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

---

## Açık Teknik Kararlar (`OPEN QUESTION`)
Aşağıdaki detaylar M0–M4 arasında ilgili aşamaya girmeden netleştirilecektir:
1. **O-001 (M1 — Split Politikası):** `yfinance` `auto_adjust=False` kullanıldığında geçmiş split'ler nedeniyle grafikte kopukluk olursa, sadece bilgilendirme/yeniden senkronizasyon mu yapılacağı yoksa ayrı split faktörü uygulanıp uygulanmayacağı (`PENDING VALIDATION`: M1 sağlayıcı testi sonrası kesinleşecek).
2. **O-002 (M1 — Sağlayıcı Rate-Limit & Cooldown):** Manuel yenileme butonu için minimum bekleme süresi (varsayım: enstrüman başına 30–60 sn cooldown).
3. **O-003 (M2 — Varsayılan İndikatör ve D/D Parametreleri):** **Kapatıldı** — bkz. [D-007](#d-007-m2-teknik-analiz-motoru-yöntemleri). EMA20 kapsam dışı bırakıldı; EMA serisi 12/26/50'dir.
4. **O-004 (M4 — Gemini Varsayılan Modeli ve Rapor JSON Şeması):** Hız/maliyet dengesine göre `.env.example` içine konulacak başlangıç model adı (`PENDING VALIDATION` — M4'te Context7 ile doğrulanacak).
