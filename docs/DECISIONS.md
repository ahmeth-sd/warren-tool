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

---

## Açık Teknik Kararlar (`OPEN QUESTION`)
Aşağıdaki detaylar M0–M4 arasında ilgili aşamaya girmeden netleştirilecektir:
1. **O-001 (M1 — Split Politikası):** `yfinance` `auto_adjust=False` kullanıldığında geçmiş split'ler nedeniyle grafikte kopukluk olursa, sadece bilgilendirme/yeniden senkronizasyon mu yapılacağı yoksa ayrı split faktörü uygulanıp uygulanmayacağı (`PENDING VALIDATION`: M1 sağlayıcı testi sonrası kesinleşecek).
2. **O-002 (M1 — Sağlayıcı Rate-Limit & Cooldown):** Manuel yenileme butonu için minimum bekleme süresi (varsayım: enstrüman başına 30–60 sn cooldown).
3. **O-003 (M2 — Varsayılan İndikatör ve D/D Parametreleri):** SMA (`20, 50, 200`), EMA (`12, 20, 26, 50`), RSI (`14`), MACD (`12, 26, 9`), BB (`20, 2`), ATR (`14`) ve destek/direnç pivot pencere/kümeleme toleransının ilk sürüm varsayılanları.
4. **O-004 (M4 — Gemini Varsayılan Modeli ve Rapor JSON Şeması):** Hız/maliyet dengesine göre `.env.example` içine konulacak başlangıç model adı (`PENDING VALIDATION` — M4'te Context7 ile doğrulanacak).
