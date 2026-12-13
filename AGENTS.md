# MarketScope AI — Agent Kuralları

Bu dosya her görevde otomatik yüklenir. Kısa tutulmuştur; ayrıntılar `docs/` altındadır.

## 1. Görev Başlangıcı
1. Her görevden önce [STATUS.md](docs/STATUS.md) ve yalnızca ilgili doküman/kaynak dosyaları oku.
2. Görev kapsamı dışına çıkma; ilgisiz klasör ve dosyaları gereksiz yere yeniden tarama.
3. Onaylanmış kararları ([DECISIONS.md](docs/DECISIONS.md)) yeni bir çelişki yoksa tekrar tartışma.

## 2. Mimari ve Güvenlik Sınırları
- **Matematik Python'da:** İndikatör ve destek/direnç hesaplamaları yalnızca backend'de deterministik yapılır; frontend veya LLM hesaplama yapmaz.
- **LLM Sınırı:** Gemini yalnızca doğrulanmış kompakt analiz snapshot'ını yorumlar; olmayan fiyat veya seviye uyduramaz.
- **Enstrüman Kimliği:** Ticker tek başına yeterli değildir; `(symbol, exchange, currency)` ve doğrulanmış `provider_symbol` birlikte kullanılır.
- **Gizlilik:** `.env`, API anahtarları, secret'lar veya kişisel hesap/bakiye bilgileri asla koda, loga, LLM promptuna veya Git'e yazılmaz.
- **Veri Doğruluğu:** Hatalı/eksik OHLCV verisi sessizce kabul edilmez; veri kaynağı ve zaman damgası izlenebilir tutulur.

## 3. Araç ve Dokümantasyon Politikası
- Güncel kütüphane API'si (`lightweight-charts` 5.x, `google-genai` vb.) gerektiğinde Context7'yi [AI_TOOLS.md](docs/AI_TOOLS.md) kurallarına göre kullan; basit görevlerde çağırma.
- Çalışma düzeni ayrıntıları için [AI_WORKFLOW.md](docs/AI_WORKFLOW.md) kurallarını izle.

## 4. Görev Tamamlama ve Kalite Kapısı
1. İlgili testleri (`pytest` / `vitest`) ve lint/tip kontrollerini (`ruff` / `tsc`) çalıştırıp yeşil olduğunu doğrula.
2. Yeni mimari/ürün kararı alındıysa [DECISIONS.md](docs/DECISIONS.md) dosyasına ekle.
3. İş bitiminde [STATUS.md](docs/STATUS.md) dosyasını güncelle.
4. Değişen dosyaları ve gerçek test sonuçlarını özetle; kullanıcı onayı olmadan sonraki göreve veya milestone'a geçme.
