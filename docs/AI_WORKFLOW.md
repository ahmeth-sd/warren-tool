# MarketScope AI — AI Agent Çalışma Akışı (`AI_WORKFLOW.md`)

Bu doküman, MarketScope AI'yı AI coding agent ile düşük token maliyeti ve yüksek tutarlılıkla geliştirme kurallarını belirler.

---

## 1. Görev Boyutu ve Kapsam Disiplini
- **Küçük Parçalar:** Her görev **2–4 dosyalık** bağımsız bir dilim olarak tanımlanır (örn. *M1.2: `MarketDataProvider` arayüzü + `YahooFinanceProvider` + birim testleri*).
- **Açık Kabul Kriterleri:** Kod yazmadan önce görevin girdi, çıktı ve test kriterleri netleştirilir.
- **Büyük Görevlerde Plan-İlk:** 4'ten fazla dosyayı veya şema/mimari değişikliğini etkileyen işlerde önce kısa plan sunulup kullanıcı onayı alınır.

## 2. Bağlam ve Okuma Protokolü
1. Her oturumda yalnızca şunları oku:
   - `AGENTS.md` (otomatik aktif)
   - [STATUS.md](STATUS.md)
   - Görevin dokunacağı modülle ilgili [ARCHITECTURE.md](ARCHITECTURE.md) bölümü ve doğrudan ilgili kaynak dosyalar.
2. İlgisiz klasörleri (ör. backend görevinde `frontend/`) tarama.
3. [DECISIONS.md](DECISIONS.md) içindeki kesinleşmiş kararları tekrar tartışmaya açma; yalnızca gerçek bir teknik çelişki keşfedilirse durup kullanıcıya bildir.

## 3. Context7 Kullanım Politikası
Context7 **geliştirme zamanında dokümantasyon doğrulama aracıdır**; uygulamanın runtime bağımlılığı değildir. Ayrıntılı kullanım kuralları [AI_TOOLS.md](AI_TOOLS.md) dosyasındadır.
- **Kullan:** Kütüphane API/sürüm davranışı belirsizse, `lightweight-charts` 5.x yazılırken, `google-genai` SDK entegre edilirken veya sürüm uyumsuzluğu çıktığında.
- **Kullanma:** Basit Python/TypeScript/CSS işlerinde, mevcut proje kodunu okurken veya her görevde otomatik olarak.

## 4. Kalite Kapısı (Test ve Lint Zorunluluğu)
Her kod görevinden sonra ilgili kontroller **gerçekten çalıştırılmadan** görev tamamlanmış sayılmaz:
- **Backend:** `uv run ruff check .` ve `uv run pytest`
- **Frontend:** `npx tsc --noEmit` ve `npm test` (Vitest)
- Testlerde geçici atlama (`skip`) veya gevşetilmiş assertion kullanılmaz.

## 5. Görev Kapanışı, Git ve İlerleme Kuralı
1. Yeni bir mimari/ürün kararı oluştuysa [DECISIONS.md](DECISIONS.md) dosyasına ekle.
2. [STATUS.md](STATUS.md) dosyasını güncelle (tamamlanan iş + sıradaki küçük görev).
3. Kullanıcıya değişen dosyaları ve gerçek komut çıktılarını özetle.
4. Başarılı ve testleri yeşil olan her alt-görev sonunda Conventional Commit öner (ör. `feat(analysis): add RSI and MACD calculators`).
5. **Kullanıcı onayı olmadan sonraki görevi veya milestone'ı kendiliğinden başlatma.**
