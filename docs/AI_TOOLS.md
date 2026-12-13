# MarketScope AI — AI Geliştirme Araçları Kılavuzu

Bu doküman, MarketScope AI geliştirme sürecinde agent tarafından kullanılabilen harici dokümantasyon araçlarını ve kullanım sınırlarını tanımlar.

---

## 1. Context7 MCP (`antigravity-plugins-partners/plugin/context7`)

**Amaç:** Kütüphane ve SDK'ların güncel, sürüme özel resmi dokümantasyonlarını ve kod örneklerini doğrudan çekerek eski eğitim verisinden kaynaklanan API hatalarını önlemek.

**Kurulum Yöntemi:** Antigravity Agent Marketplace eklentisi (ekstra manuel `mcp_config.json` düzenlemesi gerektirmez; eklenti arayüzünden açılıp kapatılabilir).

### Kullanılabilir Araçlar

| Araç | Ne İşe Yarar? | Temel Parametreler |
| :--- | :--- | :--- |
| `resolve-library-id` (`mcp_context7_context7_resolve-library-id`) | Kütüphane adını Context7 uyumlu kimliğe (`/org/project`) çözümler. | `libraryName`, `query` |
| `query-docs` (`mcp_context7_context7_query-docs`) | Çözümlenmiş kütüphane kimliği için belirli bir konuya odaklı güncel dokümantasyon getirir. | `libraryId`, `query`, `language` (opsiyonel), `version` (opsiyonel) |

> İlgili beceri: `context7-mcp` (`~/.gemini/config/plugins/context7/skills/context7-mcp/SKILL.md`).

---

## 2. Ne Zaman Çağrılmalı?

Context7 **her görevde otomatik olarak çağrılmaz**. Yalnızca aşağıdaki durumlarda kullanılmalıdır:

1. **Hızla değişen veya sürüm kırılmaları olan kütüphanelerde yeni kod yazarken:**
   * **M3 (Frontend Grafikler):** `lightweight-charts` 5.x API'leri (`addSeries`, çoklu `paneIndex`, `createSeriesMarkers`, primitive API'leri).
   * **M4 (AI Entegrasyonu):** `google-genai` SDK istemci başlatma, structured output (`response_schema`) ve model parametreleri.
   * **M0–M3 (Altyapı & Veri):** `@tanstack/react-query`, `pydantic` v2, `sqlalchemy` 2.x, `alembic` veya `yfinance` tarafında sürüme özgü belirsizlik olduğunda.
2. **Kurulum veya yapılandırma hatası alındığında:** Beklenmeyen API imza hatası veya deprecated uyarıları görüldüğünde.

---

## 3. Ne Zaman Çağrılmamalı?

Kota ve bağlam bütçesini korumak için şu durumlarda Context7 çağrılmaz:

* Genel Python, TypeScript, SQL veya Git sorularında.
* Projede zaten mevcut olan ve aynı kütüphane API'sini kullanan küçük düzenlemelerde.
* Saf matematiksel/algoritmik kodlarda (ör. `NumPy`/`Pandas` ile SMA, EMA, RSI, MACD hesaplamaları veya destek/direnç mantığı).
* Kullanıcının sorusu veya görevi tek başına yerel kod tabanını okuyarak çözülebiliyorsa.

---

## 4. Kullanım Kuralları ve Hijyen

1. **Önce proje sürümünü kontrol et:** `pyproject.toml` veya `package.json` içindeki paket sürümünü `query-docs` çağrısına `version` olarak geçir.
2. **Sorgu başına tek konu:** Geniş sorular yerine tek bir kavram sor (ör. `"createChart addSeries CandlestickSeries v5"`).
3. **Tekrar çözümleme yapma:** Aynı konuşmada bir `libraryId` biliniyorsa (`ör. /tradingview/lightweight-charts`) tekrar `resolve-library-id` çağırma; doğrudan `query-docs` kullan.
4. **En fazla 3 çağrı kuralı:** Tek bir teknik soru için 3'ten fazla `query-docs` çağrısı yapma.
5. **Gizlilik:** Context7 sorgularına asla API anahtarı, `.env` içeriği, yerel dosya yolu veya kişisel veri ekleme.
