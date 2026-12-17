# MarketScope AI — Sistem Mimarisi

> **Not:** Bu doküman tasarım referansıdır. Kod iskeleti ve veritabanı migrasyonları M0'da oluşturulacaktır.

## 1. Teknoloji Yığını

| Katman | Seçilen Teknoloji |
| :--- | :--- |
| **Backend** | Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2.x, SQLite (WAL), Alembic, `uv`, Ruff, Pytest |
| **Analiz Motoru** | Pandas, NumPy, SciPy (tamamen deterministik saf Python hesaplama) |
| **Frontend** | React, TypeScript, Vite, Tailwind CSS, TradingView Lightweight Charts 5.x, TanStack Query, Vitest |
| **Piyasa Verisi** | `MarketDataProvider` soyutlaması; MVP adaptörü `yfinance` (`auto_adjust=False`) |
| **Yapay Zekâ** | `LLMProvider` soyutlaması; `google-genai` Python SDK (model adı `.env` üzerinden) |

## 2. Sorumluluk Ayrımı

```text
[Sağlayıcı: yfinance] ──▶ [Backend: FastAPI + SQLite + Analiz + LLM] ──▶ [Frontend: React + LWC 5.x]
```

- **Backend:** Dış veri sağlayıcılarıyla konuşur; sembol/para birimi/borsa doğrulaması ve OHLCV normalizasyonu yapar; SQLite'ta önbellekler; tüm teknik indikatörleri ve destek/direnç bölgelerini hesaplar; kompakt analiz snapshot'ını üretir; Gemini çıktısını doğrular ve saklar.
- **Frontend:** Yalnızca backend API'den gelen hazır veriyi gösterir, grafikleri ve indikatör katmanlarını çizer, kullanıcı etkileşimlerini yönetir. **Frontend'de indikatör veya destek/direnç hesabı yapılmaz.**
- **LLM (Gemini):** Yalnızca backend'in ürettiği kompakt, doğrulanmış JSON analiz snapshot'ını (`~600–1200` token hedefli) Türkçe yorumlar; ham OHLCV geçmişinin tamamını almaz ve kaynak veride olmayan fiyat/seviye üretemez.

## 3. Hedef Klasör Yapısı *(M0'da Oluşturulacak)*

```text
warren-tool/
├── AGENTS.md
├── docs/                  # Kalıcı proje hafızası ve teknik dokümanlar
├── .agents/skills/        # Görev ve doğrulama becerileri
├── backend/
│   ├── pyproject.toml / uv.lock
│   ├── alembic/
│   └── app/
│       ├── core/          # Config (pydantic-settings), maskeli logging
│       ├── db/            # SQLAlchemy modelleri, SQLite oturumu
│       ├── providers/     # MarketDataProvider & LLMProvider arayüz/adaptörleri
│       ├── analysis/      # İndikatörler, destek/direnç, snapshot üretici
│       ├── services/      # Watchlist, OHLCV sync, rapor, yedekleme servisleri
│       └── api/           # FastAPI router ve şemaları
└── frontend/
    └── src/
        ├── api/           # Backend istemcisi ve TanStack Query hook'ları
        ├── components/    # Watchlist, Lightweight Charts 5.x, AI rapor paneli
        └── pages/
```

## 4. Veritabanı Tasarımı (SQLite — Hedef 6 Çekirdek Tablo)

> **Durum:** Tasarım aşamasında (`M0` Alembic ilk migrasyonu ile oluşturulacak).

1. **`instruments`**
   - Kanonik enstrüman kaydı: `id`, `symbol`, `exchange`, `currency`, `asset_type`, `name`, `timezone`, `is_active`, `created_at`.
   - Kısıt: `UNIQUE(symbol, exchange, currency)` — aynı ticker'ın farklı borsa/para biriminde çakışmasını engeller.
2. **`instrument_provider_mappings`**
   - Sağlayıcıya özel eşleme: `id`, `instrument_id` (FK), `provider_name`, `provider_symbol`, `is_verified` (bool), `verified_at`.
   - Kısıt: `UNIQUE(provider_name, provider_symbol)` ve `UNIQUE(instrument_id, provider_name)`.
3. **`watchlist_items`**
   - Takip listesi: `id`, `instrument_id` (FK, UNIQUE), `sort_order`, `created_at`.
4. **`ohlcv_bars`**
   - Normalize fiyat barları: `instrument_id` (FK), `timeframe` (`1m..3mo`, provider-native), `bar_date` (`YYYY-MM-DD`), `bar_timestamp` (tarih veya provider-local tz-aware timestamp), `open`, `high`, `low`, `close`, `adj_close`, `volume`, `source_provider`, `fetched_at`.
   - PK: `(instrument_id, timeframe, bar_timestamp)`.
   - *Not ([D-001](DECISIONS.md#d-001-fiyat-düzeltme-politikası-auto_adjustfalse)):* `open/high/low/close` teknik analiz için kullanılır; `adj_close` ayrı sütun olarak saklanır.
5. **`sync_states`**
   - Cache ve hata izleme: `instrument_id` (FK), `timeframe`, `last_fetched_at`, `last_bar_date`, `last_bar_timestamp`, `data_delay_note`, `last_status`, `last_error`.
   - PK: `(instrument_id, timeframe)`.
6. **`ai_reports`**
   - Rapor arşivi: `id`, `instrument_id` (FK), `timeframe`, `as_of_bar_date`, `currency`, `data_source`, `data_delay_note`, `provider_name`, `model_name`, `prompt_version`, `input_snapshot_json`, `report_json`, `report_markdown`, `created_at`.

## 5. Veri Akışı, Doğrulama ve Önbellekleme
- **Sağlayıcı İzolasyonu:** `MarketDataProvider` arayüzü sayesinde MVP'deki `yfinance` adaptörü ileride Twelve Data veya Interactive Brokers ile değiştirilebilir.
- **OHLCV Doğrulaması:** Kayıt öncesi `high >= max(open, close)`, `low <= min(open, close)`, `close > 0`, `volume >= 0`, `NaN` ve timezone kuralları kontrol edilir. Geçersiz barlar sessizce kabul edilmez; doğrulama ve mapping testleri tek hatalı barı reddeder. Sync, Yahoo'nun tekil geçmiş OHLCV hatalarını (en fazla 25 satır) kimliğiyle loglayıp `data_delay_note` alanında sayarak atlar; sınır aşılırsa veya geçerli bar kalmazsa hata verir ([D-018](DECISIONS.md#d-018-seans-takvimi-tabanlı-günlük-tamamlanma-grace-period-ve-veri-kalitesi)).
- **Enstrüman Eşleme:** Kanonik `(symbol, exchange, currency)` kimliği korunur; sağlayıcı sembolü ayrı mapping'de tutulur. `verify_mapping` metadata (isim/exchange/currency/timezone) ve tarihsel OHLCV örneğiyle doğrulanmış mapping'ler sync'e açılır; doğrulanmamış mapping sync'e girmez. Yahoo metadata'sında ISIN yoktur; ISIN seviyesinde doğrulama yapılmaz ([D-017](DECISIONS.md#d-017-m61-avrupa-etf-yahoo-mapping-doğrulaması-ve-ilk-senkronizasyon)).
- **Bar Tamamlanması:** Tamamlanmamış barlar tüm API yanıtlarında `is_complete`/`incomplete` metadata'sıyla işaretlenir; grafik tüm saklı barları gösterirken teknik analiz snapshot'ı ve Gemini girdisi yalnız tamamlanmış barları kullanır. Günlük tamamlanma exchange seans kapanışı + 30 dk grace period sonrasıdır; hafta sonu/tatil, farklı borsa seansları ve DST dikkate alınır, bilinmeyen exchange için exchange-local takvim gününe geçiş muhafazakâr fallback'tir. Intraday son seans barı seans kapanışında biter; `1wk`/`1mo`/`3mo` periyot sonu kuralları korunur ([D-018](DECISIONS.md#d-018-seans-takvimi-tabanlı-günlük-tamamlanma-grace-period-ve-veri-kalitesi)).
- **Cache ([D-004](DECISIONS.md#d-004-piyasa-verisi-önbellek-cache-politikası)):** `1d`/`1wk` için varsayılan TTL 6 saattir. TTL süresi dolmamışsa SQLite'tan servis edilir; kullanıcı istediğinde manuel yenileme tetikleyebilir.
- **Sağlayıcı Hata Toleransı:** `yfinance` rate-limit veya ağ hatası verdiğinde yerel DB'de mevcut veri varsa bayat/önbellek uyarısıyla sunulmaya devam edilir.

## 6. Teknik Analiz ve LLM Soyutlaması
- **İndikatörler (`analysis/indicators.py`):** Yeterli bar yoksa hata vermek yerine ilgili seriyi `null` ve bilgi notuyla döner.
- **Destek / Direnç (`analysis/support_resistance.py`):** Modüler `SupportResistanceDetector` arayüzü arkasında yerel pivot tespiti + ATR/yüzde bazlı kümeleme ile tek çizgi yerine fiyat bölgeleri (`zone_low`, `zone_high`, `touches`, `strength`) üretir *(varsayım — kesin parametreler M2'de `O-003` ile netleşecek)*.
- **AI Snapshot & Doğrulama:** `LLMProvider` yalnızca kompakt analiz JSON'u alır. Gemini yanıtı Pydantic şeması ve kaynak-sayı tutarlılık kontrolünden geçtikten sonra `ai_reports` tablosuna yazılır.
- **AI Rapor Mimarisi (M4.1 — [D-019](DECISIONS.md#d-019-m41-çok-vadeli-yatırımcı-odaklı-ai-rapor-mimarisi)):** Rapor, günlük `1d` (kısa vade) ve doğrulanmış `1wk` (orta/uzun vade) snapshot'ları ayrı ayrı değerlendirilerek üretilir; timeframe göstergeleri birbirine karıştırılmaz, haftalık veri yoksa/yetersizse günlükten türetilmez ve açıkça belirtilir. Gemini girdisi `daily_analysis`, `weekly_analysis`, `instrument_metadata`, `data_freshness` ve `analysis_context` alanlarını içerir; destek/direnç `distance_pct`, SMA/EMA uzaklıkları, RSI bölgesi, MACD histogram yönü/değişimi, trend sınıflandırma girdileri ve veri tazeliği/yeterliliği backend'de deterministik hesaplanır. Gemini yalnızca `AIReportDraft` yapılandırılmış JSON'unu üretir; backend Pydantic + anlamsal doğrulama (fiyat/tarih/yüzde/gösterge/seviye tutarlılığı, vade yeterliliği, yasaklı tavsiye/olasılık/hacim ifadeleri) ve `data_quality` zenginleştirmesini yapar, Markdown'u deterministik renderer ile üretir. Şema `2.0.0`, input pack `2.0.0` ve prompt sürümü (`m4.1-report-v4`) hash'e dahildir; eski `1.0.0` raporlar `LegacyAIReportContent` ve legacy renderer/UI yolu ile okunabilir kalır.

## 7. Güvenlik ve Bütünlük Kuralları
- `.env` Git'e girmez; `.env.example` şablon olarak tutulur.
- `SecretStr` ve merkezi log maskeleme filtresi API anahtarlarının loglara yazılmasını önler.
- SQLite `PRAGMA journal_mode=WAL` ve `PRAGMA foreign_keys=ON` ile çalışır; yedekleme için `sqlite3.Connection.backup()` kullanılır.
