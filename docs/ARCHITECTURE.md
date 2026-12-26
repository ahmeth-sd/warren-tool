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
- **AI Rapor Mimarisi (M4.1 — [D-019](DECISIONS.md#d-019-m41-çok-vadeli-yatırımcı-odaklı-ai-rapor-mimarisi)):** Rapor, günlük `1d` (kısa vade) ve doğrulanmış `1wk` (orta/uzun vade) snapshot'ları ayrı ayrı değerlendirilerek üretilir; timeframe göstergeleri birbirine karıştırılmaz, haftalık veri yoksa/yetersizse günlükten türetilmez ve açıkça belirtilir. Gemini girdisi `daily_analysis`, `weekly_analysis`, `instrument_metadata`, `data_freshness` ve `analysis_context` alanlarını içerir; destek/direnç `distance_pct`, SMA/EMA uzaklıkları, RSI bölgesi, MACD histogram yönü/değişimi, trend sınıflandırma girdileri ve veri tazeliği/yeterliliği backend'de deterministik hesaplanır. Gemini yalnızca `AIReportDraft` yapılandırılmış JSON'unu üretir; backend Pydantic + anlamsal doğrulama (fiyat/tarih/yüzde/gösterge/seviye tutarlılığı, vade yeterliliği, yasaklı tavsiye/olasılık/hacim ifadeleri) ve `data_quality` zenginleştirmesini yapar, Markdown'u deterministik renderer ile üretir. Şema `2.0.0`, input pack `2.0.0` ve prompt sürümü (`m4.1-report-v5`) hash'e dahildir; eski `1.0.0` raporlar `LegacyAIReportContent` ve legacy renderer/UI yolu ile okunabilir kalır.

## 7. Güvenlik ve Bütünlük Kuralları
- `.env` Git'e girmez; `.env.example` şablon olarak tutulur.
- `SecretStr` ve merkezi log maskeleme filtresi API anahtarlarının loglara yazılmasını önler.
- SQLite `PRAGMA journal_mode=WAL` ve `PRAGMA foreign_keys=ON` ile çalışır; yedekleme için `sqlite3.Connection.backup()` kullanılır.

## 8. Watchlist ve Yatırımcı Paneli (M7 — [D-020](DECISIONS.md#d-020-m7-watchlist-ve-yatırımcı-paneli-mimarisi))
- **Veri modeli:** Yeni migration yoktur; `watchlist_items` (`instrument_id` benzersiz, `ON DELETE RESTRICT`, `sort_order`) kullanılır. Listeden çıkarma yalnız izleme satırını siler; enstrüman, OHLCV, sync state ve AI raporları korunur.
- **Watchlist API:** `GET /api/watchlist`, `POST /api/watchlist` (409 mükerrer, 404 bilinmeyen enstrüman), `DELETE /api/watchlist/{instrument_id}` (204), `PATCH /api/watchlist/reorder` (atomik doğrulama) ve `GET /api/watchlist/search?q=` (sembol/isim, LIKE joker kaçışı, `is_in_watchlist`).
- **Toplu dashboard:** `GET /api/dashboard` salt okunurdur; sabit 5 SELECT ile özet ve enstrüman satırlarını döner (enstrüman başına sorgu yok). Günlük/haftalık snapshot'lar M6 tamamlanmış bar kurallarıyla `TechnicalAnalysisService.snapshot_from_rows` üzerinden hesaplanır; trend backend'de sınıflandırılır. Durumlar: `current`, `partial`, `stale` (günlük >5 gün / haftalık >14 gün), `missing`, `error` (geçersiz saklı bar). `summary` toplam, trend dağılımı, `stale_or_missing_count`, `data_issues_count`, son başarılı sync ve panelin en güncel AI raporunu taşır; enstrüman başına v1/v2 uyumlu `latest_ai_report` bulunur. Dashboard provider veya Gemini çağırmaz.
- **Toplu senkronizasyon:** `POST /api/dashboard/sync` gövdesi `{timeframe: "1d" | "1wk", instrument_ids?: number[]}`; ID'ler tekilleştirilir, izleme listesiyle sınırlanır, mevcut sync servisi sıralı ve `refresh=true` ile kullanılır, her enstrüman için `success`/`error` döner. Tek enstrüman sync sözleşmesi (`POST /api/instruments/{id}/sync`) değişmez.
- **Frontend:** Hafif History API yönlendirmesiyle `/` `Dashboard` (özet kartları, aranabilir/filtrelenebilir/sıralanabilir izleme tablosu, ekleme/kaldırma/sıralama, tek/toplu sync ve manuel AI raporu) ve `/instrument/:id` mevcut `ChartWorkspace` (M6'nın 12 provider-native timeframe'i) olur. Panel açılışı tek `GET /api/dashboard` çağrısı yapar; AI raporu yalnız manuel butonla üretilir. Frontend'de indikatör/S-R hesabı yapılmaz.

## 9. Portföy Defteri ve Çok Para Birimli Değerleme (M8/M8.2 — [D-021](DECISIONS.md#d-021-m8-portföy-defteri-ağırlıklı-ortalama-maliyet-ve-çok-para-birimli-değerleme-mimarisi), [D-023](DECISIONS.md#d-023-m82-raporlama-para-birimi-tryusdeur-ve-tarihsel-maliyet-entegrasyonu), [D-024](DECISIONS.md#d-024-m82-denetim-düzeltmeleri--veri-tazeliği-ayrıntılı-fx-uyarıları-üçlü-kur-ve-yuvarlama-politikası))
- **Veri modeli:** `0005_portfolio_ledger` eklemeli migration'ı beş tablo ekler: `portfolio_accounts` (benzersiz ad, `TRY/USD/EUR` para birimi, tür), `portfolio_transactions` (hesap, tür, tarih, miktar, fiyat, ücret, para birimi, işlem anı kuru, enstrüman/manuel varlık/hedef hesap FK'leri, parmak izi), `manual_assets`, `manual_asset_valuations` (salt-eklemeli, `source=manual`), `fx_rates` (tarihe göre güncel kur). Parasal/miktar alanları `Decimal` olarak hesaplanır ve `ScaledDecimal` ile ölçekli `BigInteger` saklanır (8 ondalık; kur 10 ondalık).
- **Hesaplama (`services/portfolio_calculator.py`):** Saf `Decimal` defter oynatıcı işlemleri `(executed_at, id)` sırasıyla işler; ağırlıklı ortalama maliyet, alış ücretlerinin maliyete eklenmesi, SELL≤pozisyon doğrulaması, nakit türetimi (negatif nakit görünür), transferin net-sıfır etkisi, tarihsel raporlama maliyeti (`cost_basis_reporting`) ve TRY/USD/EUR raporlama para birimi için fiyat/kur etkisi ayrıştırmalı gerçekleşmiş/gerçekleşmemiş K/Z, temettü/ücret toplamları buradadır. `FxTable.rate_at` tarihsel doğrudan/ters/çapraz kur, `resolve` ise kullanılan saklı FX çiftlerini döndürür; üçlü para birimi fallback'i `tx.fx_rate × tarihsel hesap→raporlama kuru` ile kesin çapraz üretir. Eksik tarihsel/güncel kur `null` + `missing_historical_fx`/`missing_current_fx` (legacy `missing_fx` korunur) ve `warning_details` ile raporlanır; 5 günü aşan güncel fiyat/kur `stale_price`/`stale_fx` üretir. Enstrüman güncel fiyatı son tamamlanmış `1d` bar kapanışı, manuel varlık fiyatı en son değerlemedir; eksik veri tahmin edilmez.
- **Servis ve API (`services/portfolio.py`, `/api/portfolio`):** Hesap CRUD, işlem CRUD (düzenleme/silmede tüm defteri yeniden doğrulama; SHA-256 parmak iziyle mükerrer engeli ve `allow_duplicate=true` onayı), manuel varlık CRUD + salt-eklemeli değerleme ekleme, kur ekleme ve sağlayıcıdan iyi çaba yenileme (`USDTRY=X`, `EURTRY=X`, `EURUSD=X`), `reporting_currency` (varsayılan TRY) + legacy `display_currency` ile özet/pozisyon/dağılım. Özet `used_fx_rates` (çift bazlı `as_of_date`/`age_days`/`stale`), ayrıştırılmış uyarı sayaçları ve `warning_details` döndürür; raporlama alanları 8 ondalık residual politikasıyla yayınlanır. İş mantığı servis katmanındadır; rotalar incedir.
- **Frontend:** `/portfolio` ayrı rotası (History API) ve başlık gezinmesi; raporlama para birimi seçimi (TRY varsayılan/USD/EUR), özet kartları (raporlama piyasa değeri/maliyet/K/Z, “Gerçekleşmemiş Pozisyon Getirisi”, kullanılan FX kurları kartı), varlık/para birimi dağılım çubukları, pozisyon tablosu (varlık para birimi, fiyat etkisi ve kur etkisi açılabilir `Detay` alanında; fiyat tarihi satır bazında), hesap yönetimi, işlem defteri formu/geçmişi, manuel varlık ve değerleme geçmişi, döviz kuru paneli; Türkçe yükleme/boş/eksik/eski veri/API hatası durumları, `tr-TR` tutar/yüzde formatı ve K/Z renk ayrımı.
- **Migration durumu:** Kullanıcı DB'sine uygulanmadı; uygulama öncesi yedek + `PRAGMA integrity_check` ve geri alma adımları D-021'dedir.

## 10. Yatırımcı Profili, Karar Günlüğü ve Bağlamsal Sorular (M9.1 — [D-025](DECISIONS.md#d-025-m91-yatırımcı-profili-ve-karar-günlüğü-mimarisi))

- **Veri modeli:** `0006_investor_memory` eklemeli migration'ı beş tablo ekler: `investor_profile_revisions` (tek kullanıcı, salt-eklemeli; güncel profil en yüksek `version_no`), `decision_entries` (stabil karar kimliği; enstrüman/manuel varlık FK `ON DELETE RESTRICT`; ikisi de boş portföy düzeyi; `status` `open/closed`), `decision_revisions` (salt-eklemeli `thesis`/`expectation`/`review_date`/`change_type`/`change_reason`; UNIQUE `decision_id/version_no`), `investor_settings` (tek satır `id=1`, `contextual_prompts_enabled`), `prompt_dismissals` (`prompt_type`, `target_key`, `condition_fingerprint`, `action`, `snoozed_until`; UNIQUE `prompt_type/target_key`). M8 tabloları ve `ai_reports` değişmez. `trg_decision_entries_no_reopen` SQLite trigger'ı `closed` kararın `open`'a dönmesini DB seviyesinde engeller; servis katmanı da kapalı karara güncelleme/kapatma/yeniden açma isteklerini 409 ile reddeder. Kapatma revizyonu ve status güncellemesi tek transaction'da yazılır, hata halinde birlikte geri alınır.
- **Profil (`services/investor.py`):** Yalnızca beş alan (risk toleransı, yatırım ufku, likidite ihtiyacı, hedefler, kısıtlar). `PUT /api/investor/profile` her çağrıda yeni revizyon üretir; kaynak `manual_edit` veya `self_assessment`. `GET /profile/revisions` tüm geçmişi yeniden eskiye döner. Fiziksel silme ve otomatik hatırlatma yoktur.
- **Karar günlüğü:** Opsiyonel; alım anında, sonrasında veya görüş değiştiğinde eklenir, hiçbir işlem için zorunlu değildir. `GET/POST /api/investor/decisions`, `GET/PATCH /api/investor/decisions/{id}`, `POST /api/investor/decisions/{id}/close`. `PATCH` `updated`/`view_changed` revizyonu ve zorunlu `change_reason` üretir; kapatma `closed` revizyonu üretir; eski içerik korunur; kapalı karar yeniden açılamaz.
- **Bağlamsal sorular:** `services/investor.py` içindeki tek `compute_condition_fingerprint` yardımcısı canonical JSON (`sort_keys`, sabit `separators`, UTF-8) + SHA-256 ile hedef bazlı parmak izi hesaplar. `GET /api/investor/prompts` deterministik olarak en fazla bir soru döner: `decision_review_due` (`review_date <= bugün` açık karar, `target_key=decision:{id}`) önceliklidir; yoksa açık kararı olmayan pozisyon için `new_position_rationale` (`target_key=instrument:{id}` / `manual_asset:{id}`). `POST /prompts/snooze` 7 gün (`snoozed`, `snoozed_until` UTC) erteler; `POST /prompts/dismiss` koşul parmak izi değişene kadar (`dismissed`) gizler. Gönderilen fingerprint güncel değilse 409; hedef artık aday değilse 404. `GET/PUT /preferences` ile tüm sorular kapatılabilir. Sorular yalnızca `/investor` sayfasında gösterilir.
- **Sınırlar:** Profil/karar/soru işlemleri yalnızca yerel SQLite kullanır; market-data sağlayıcı, sync veya AI çağırmaz. Pozisyon adayları `build_portfolio_overview` üzerinden salt-okunur okunur; M8 servis/hesaplayıcı/API sözleşmeleri değiştirilmez.
- **Frontend:** `/investor` rotası (History API) ve "Yatırımcı" gezinmesi; `ProfilePanel`, `DecisionsPanel`, `ContextualPromptCard` bileşenleri ve `api/investor.ts` React Query hook'ları. `/portfolio` yalnızca `/investor` bağlantısı verir. `apiGetRaw` JSON `null` yanıtları için isteğe bağlı `allowNull` destekler.
- **Migration durumu:** `0006_investor_memory` yalnız disposable test DB'lerinde upgrade/downgrade testinden geçmiştir; gerçek kullanıcı DB'sine uygulanmamıştır. Uygulama öncesi yedek + `PRAGMA integrity_check` + açık kullanıcı onayı gerekir.

## 11. Onaylı Portföy ve Profil AI Değerlendirmesi (M9.2 — [D-026](DECISIONS.md#d-026-m92-onaylı-veri-minimizasyonlu-portföy--profil-ai-değerlendirmesi-uygulandı))

- **Veri modeli:** Eklemeli `0007_portfolio_reviews` migration'ı `portfolio_review_reports` tablosunu ekler: `reporting_currency`, `profile_revision_id` (`investor_profile_revisions` FK, `RESTRICT`, nullable), `decision_revision_ids` (JSON), `included_optional_fields` (JSON), `include_absolute_amounts`, `payload_hash`, `provider_name`, `model_name`, `prompt_version`, `schema_version`, `input_snapshot_json` (onaylı tam payload), `report_json`, `report_markdown`, sunucu UTC `consent_confirmed_at`, `created_at`. M4.1 `ai_reports`, M8 ve M9.1 tabloları değişmez.
- **Önizleme/onay servisi (`services/portfolio_reviews.py`):** `build_portfolio_review_context` portföy özeti, güncel profil ve açık kararları okuyarak canonical JSON + SHA-256 `payload_hash` üretir; `POST /api/portfolio/reviews/preview` provider çağırmaz. `POST /api/portfolio/reviews` `consent=true` + `payload_hash` + seçimleri ister, payload'ı aynı seçimlerle yeniden üretir, hash uyuşmazlığında provider çağırmadan 409 döner, onay zamanını sunucu UTC olarak kaydeder. Provider'a giden payload = onaylanan = `input_snapshot_json`. Reuse anahtarı `payload_hash + provider + model + prompt + schema`; `force` yeni kayıt üretir; `DELETE /api/portfolio/reviews/{id}` kaydı, payload'ı ve raporu kalıcı siler, silinen kayıt reuse edilmez.
- **Veri minimizasyonu:** Varsayılan payload yalnız raporlama para birimi dağılım/getiri yüzdeleri, yapılandırılmış profil enum'ları, açık kararların yapılandırılmış özeti ve kodlu veri kalitesi sayaç/uyarılarını içerir. `include_absolute_amounts` ve `objectives`/`constraints`/`thesis`/`expectation`/`change_reason` opt-in'dir; `options` bloğu seçimleri ve hash'i yansıtır. Hesap/broker adları, işlem notları, ham işlem defteri, hesap bazlı nakit detayları, pozisyon mutlak tutarları ve `profile.change_note` her zaman hariçtir. Açık kararlar `(review_date, id)` sırasıyla 25 kayıtla sınırlanır; `decisions_truncated` ve `decisions_total_open` preview'da döner.
- **Ayrı AI sözleşmesi:** `portfolio_review_schema.py` (`1.0.0`), `portfolio_review_prompt.py` (`m9.2-portfolio-review-v2`), `portfolio_review_validation.py` ve `portfolio_review_markdown.py`. Semantik doğrulama payload'da olmayan sayı/tarih, alım-satım tavsiyesi, uygunluk puanı, hedef getiri/garanti ifadelerini reddeder (502, kayıt yazılmaz); prompt'un izin verdiği yuvarlamayı kabul eder ve olumsuzlama cümlelerindeki yasaklı kavramları yanlış pozitif saymaz. Markdown backend'de deterministik render edilir; frontend model çıktısını HTML olarak yorumlamaz.
- **Frontend:** `/investor` içindeki `PortfolioReviewPanel` para birimi/gizlilik seçimleri, tam JSON + hash önizlemesi, açık onay kutusu, `force`, üretim, arşiv/detay ve onaylı kalıcı silme akışını sağlar; `/portfolio` yalnızca `/investor` bağlantısı vermeye devam eder.
- **Migration durumu:** `0007_portfolio_reviews` yalnız disposable test DB'lerinde `0006→0007→0006→0007` turuyla doğrulanmıştır; 2026-12-22 salt-okunur kontrolde kullanıcı DB'si `0007` head'de görülmüştür. Herhangi bir migration öncesi yedek + `PRAGMA integrity_check` + açık kullanıcı onayı kuralı korunur.

## 12. Otomatik Senkronizasyon ve Portföy AI Hata Onarımı (M10 — [D-028](DECISIONS.md#d-028-m10-otomatik-piyasa-senkronizasyonu-ve-portföy-ai-hata-onarımı))

- **Otomatik senkronizasyon (`services/auto_sync.py`):** FastAPI lifespan'inde başlatılan tek daemon `AutoSyncService` thread'i, `AUTO_SYNC_INTERVAL_SECONDS` (varsayılan 60) aralığında ve hemen ilk turda aktif + doğrulanmış mapping'li enstrümanların mevcut timeframe'lerini + `1d`/`1wk` hedeflerini mevcut `MarketDataSyncService` ile sıralı sync eder. `AUTO_SYNC_ENABLED` varsayılan açık; `app_env="test"` altında açıkça verilmedikçe kapalı. Piyasa kapalı/tamamlanmış bar ve intraday timeframe süresi kontrolleriyle gereksiz provider isteği önlenir; `_sync_guard` çakışmayı, per-instrument hata izolasyonu diğerlerinin güncellenmesini engeller; başarısızlık `sync_states` üzerinde görünür kalır ve eski barlar korunur. `stop()` kapanışta görevi sonlandırır; manuel sync uçları değişmez. Dashboard salt-okunur yanıtı 60 sn'de bir yenilenir; son başarılı sync/veri zamanı/hata durumu mevcut API ve stale etiketleriyle sunulur.
- **AI sağlayıcı hata sınıflandırması (`ai/providers/gemini.py`, `ai/errors.py`):** Interactions API'nin public `google.genai.errors` dışındaki hata ailesi (`InternalServerError` vb.) de yakalanır; 5xx `LLMUnavailableError`, 400 `LLMInvalidRequestError`, 404 `LLMModelNotFoundError`, auth/rate/timeout ayrı türlere eşlenir. Loglara yalnız güvenli tanılama alanları yazılır, yanıtlara ham sağlayıcı içeriği sızmaz; M9.2 ve M4.1 rotaları kategoriye özgü güvenli HTTP kodu/mesaj döndürür ve başarısız istek kaydedilmez.

## 13. M10 Stage 2/2.1 Kripto Defteri, Aktarım Güvenliği ve Toplu Import (D-030, D-031)

- **Modüler monolith sınırı:** Yeni yetenekler ayrı bir servis/queue katmanı veya plugin framework eklenmeden mevcut FastAPI + SQLAlchemy + saf `Decimal` calculator yapısı içinde uygulanır. Router'lar ince kalır; hesaplama `services/portfolio_calculator.py`, defter işlemleri `services/portfolio.py`, toplu import doğrulama/yazımı `services/portfolio_bulk.py`, provider sınırları `services/import_adapters.py` içinde tutulur.
- **Kripto defteri (`0008`):** `instruments.asset_type='crypto'`; `portfolio_transactions` üzerinde ikincil varlık, farklı varlık fee'si, `total_value`, `valuation_method` ve `transfer_group_id` alanları; `import_batches` ve `import_source_rows` gizlilik sınırlı audit tabloları. `BUY/SELL/SWAP`, farklı varlık fee'si, `REWARD`, `OPENING_BALANCE`, transfer ve bilinmeyen maliyet semantiği tek defter replay'inde korunur.
- **Transfer semantiği (`0009`):** `ASSET_TRANSFER_IN/OUT` yalnız farklı hesaplar arasındaki aynı varlık/miktar iç transferdir. `EXTERNAL_TRANSFER_IN/OUT` tek taraflı dış cüzdan hareketleridir; bilinen maliyet `total_value` + `cost_basis`, sıfır maliyet `total_value=0` + `cost_basis`, bilinmeyen maliyet iki alan `NULL` ile ayrılır. `TOKEN_MIGRATION_IN/OUT` aynı hesapta farklı varlıklar arasında çalışır; kaynaktan çıkarılan toplam maliyet tabanı hedef miktarına göre ölçeklenmeden aktarılır ve hedefteki mevcut WAC ile birleştirilir. Bu üç akış satış, gelir veya realized P/L üretmez. `/asset-transfers`, `/external-transfers` ve `/token-migrations` atomik oluşturma uçlarıdır; `0008` upgrade'i mevcut `ASSET_TRANSFER` kayıtlarında, `0009` downgrade'i yeni transfer semantiği kayıtlarında veri kaybını/otomatik sınıflandırmayı önlemek için durur.
- **İşlem düzenleme güvenliği (K1):** Genel PUT/DELETE yalnız `BUY/SELL/DEPOSIT/WITHDRAWAL/FEE/DIVIDEND` türlerinde ve tüm gelişmiş alanlar boşken çalışır. `TRANSFER` ve gelişmiş/kripto transfer kayıtları salt okunurdur; PUT mevcut kaydı ve yeni payload'ı mutasyondan önce doğrular, DELETE aynı guard'ı uygular. Gelişmiş alan kümesi ORM/payload alanlarından türetilir; yeni muhasebe alanları eklendiğinde guard fail-closed kalır.
- **Toplu import (`services/portfolio_bulk.py`):** Parse ve normalize DB yazma dışında yapılır. Bulk servis hesap/enstrüman/defter/fingerprint verilerini bir kez yükler, adayları bellekte doğrular, duplicate kontrolünü set tabanlı yapar ve tüm adayları tek bir defter replay'iyle doğrular. Herhangi bir doğrulama hatasında DML yapılmaz. Geçerli adaylar işlem satırları, `ImportBatch` ve toplu `ImportSourceRow` kayıtlarıyla aynı dış transaction'da yazılır; satır başına flush yoktur. Servis commit/rollback çağırmaz; transaction sahibi API route/caller'dır. Flush, audit veya DB kısıt hatasında tüm işlem geri alınır; SQLite yazma çakışması açık hata döndürür, otomatik retry yapılmaz.
- **Import adapter registry (`services/import_adapters.py`):** Minimum `detect → parse → build_preview → commit_enabled/ensure_committable → commit` sözleşmesi IBKR ve Binance için ortaktır. Provider'a özgü preview DTO'ları korunur. IBKR parser/preview/commit/response/fingerprint/audit davranışı mevcut sözleşmeyle aynı kalır. Binance adapter Stage 1 detection/parse/preview yapar ve commit çağrısında mevcut 422 salt-okunur cevabını korur; Binance commit handler'ı veya gerçek import yazma yolu yoktur.
- **Reward görünürlüğü (K4):** Calculator'daki mevcut `reward_income_*` state'leri pozisyon, hesap ve portföy view'larına taşınır; overview → Pydantic → TypeScript → özet kartı/pozisyon/hesap UI zinciriyle sunulur. Reward income nakit, piyasa değeri, realized/unrealized K/Z veya getiri yüzdesine dahil değildir. Kapanmış pozisyon geçmişi hesap/portföy toplamında korunur; sıfır `0`, eksik FX `null` ve mevcut FX uyarılarıyla raporlanır.
- **Migration ve kapsam durumu:** `0008` ve `0009` yalnız disposable test DB'lerinde doğrulanmıştır; gerçek kullanıcı DB'sine uygulanmamıştır. Binance gerçek commit/import Stage 3'e aittir ve bu mimari dokümantasyonuyla etkinleştirilmiş sayılmaz. IBKR parser/preview/commit davranışı değiştirilmemiştir; K2 bulk altyapısı IBKR commit'ini aynı response sözleşmesiyle kullanır.
