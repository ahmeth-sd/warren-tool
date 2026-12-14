# MarketScope AI

Kişisel kullanım için **local-first** yatırım araştırma ve teknik analiz uygulaması.

**Güncel Durum (2026-12-14):** M0–M5 tamamlandı; MVP yerel kullanım için hazır. Sıradaki öneri: M6 (watchlist, gerçek Gemini doğrulaması vb.).

- Mimari ve dokümantasyon: [ARCHITECTURE.md](docs/ARCHITECTURE.md)
- Ürün kararları (ADR): [DECISIONS.md](docs/DECISIONS.md)
- Yol haritası: [ROADMAP.md](docs/ROADMAP.md)
- Güncel durum: [STATUS.md](docs/STATUS.md)

---

## Yerel Geliştirme Kurulumu (Backend)

### Önkoşullar
- `uv` (Python 3.12+ otomatik yönetilir)

### 1. Ortam Dosyasını Hazırlama
```powershell
Copy-Item .env.example .env
```

### 2. Bağımlılıkları Kurma
```powershell
cd backend
uv sync
```

### 3. Veritabanı Migrasyonları
Alembic, veritabanı adresini `.env` içindeki `DATABASE_URL` üzerinden okur; varsayılan değer `sqlite:///./data/marketscope.db`'dir.
```powershell
cd backend
uv run alembic upgrade head
uv run alembic current
```
Geliştirme ortamında şemayı sıfırlamak için (veriler silinir):
```powershell
uv run alembic downgrade base
```

### 4. Başlangıç Enstrümanları, Sembol Doğrulama ve Manuel Sync (M1.2)
`yfinance` bağımlılığı `backend/pyproject.toml` içinde tanımlıdır; `uv sync` ile kurulur. Migrasyonlardan sonra başlangıçtaki 10 enstrümanı ve sağlayıcı eşlemelerini idempotent şekilde seed edin:
```powershell
cd backend
uv run python -m app.db.seed
```
Seed, tüm mapping'leri `is_verified=False` olarak oluşturur. Hiçbir mapping varsayımla doğrulanmış sayılmaz; senkronizasyon yalnızca aktif enstrüman ve doğrulanmış mapping ile çalışır.

Backend sunucusunu başlatın:
```powershell
cd backend
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Sağlık kontrolleri:
- Liveness: `http://127.0.0.1:8000/api/health`
- Readiness (DB): `http://127.0.0.1:8000/api/health/ready`

Önce `GET http://127.0.0.1:8000/api/instruments` ile enstrüman ID'lerini alın. Bir mapping'i sağlayıcı metadata'sı ve kısa tarihsel örnekle doğrulamak için (`{instrument_id}` yerine gerçek ID yazın):
```powershell
Invoke-RestMethod -Method Post "http://127.0.0.1:8000/api/instruments/{instrument_id}/mappings/yfinance/verify"
```

Manuel senkronizasyon ve veri okuma örnekleri:
```powershell
# Günlük sync (6 saatlik cache geçerliyse sağlayıcı çağrılmaz)
Invoke-RestMethod -Method Post "http://127.0.0.1:8000/api/instruments/{instrument_id}/sync?timeframe=1d"

# Haftalık sync + cache bypass
Invoke-RestMethod -Method Post "http://127.0.0.1:8000/api/instruments/{instrument_id}/sync?timeframe=1wk&refresh=true"

# Saklanan barlar ve son sync durumu
Invoke-RestMethod "http://127.0.0.1:8000/api/instruments/{instrument_id}/bars?timeframe=1d&limit=500"
Invoke-RestMethod "http://127.0.0.1:8000/api/instruments/{instrument_id}/sync-state?timeframe=1d"
```

Notlar:
- Varsayılan cache TTL'i 6 saattir; `refresh=true` cache'i atlar. Provider hatasında mevcut barlar korunur ve `SyncState` `failed` olarak işaretlenir.
- Yahoo Finance haftalık barları Pazartesi etiketiyle döndürür; uygulama aynı haftanın günlük barlarından gerçek son işlem gününü bulur, haftalık OHLCV değerlerini değiştirmeden `bar_date`'i günceller.
- 2026-12-13 geçici DB denetiminde düz aday sembollerle SMH, SPY, QQQ, NVDA, AAPL ve MSFT eşleşti; VWRA, VUAA, CSPX ve VWCE Yahoo tarafından tanınmadığı için doğrulanmamış/açık mapping olarak kaldı. Bu mapping'ler düzeltilip metadata + tarihsel veriyle doğrulanmadan senkronizasyona açılmaz.
- Eşzamanlı sync koruması tek süreç (localhost MVP) içindir; çok süreçli dağıtımda süreçler arası kilit sağlamaz.

### 5. Teknik Analiz Endpoint'i (M2)

Saklı günlük (`1d`) barlardan deterministik snapshot üretir; bu endpoint sync veya provider çağrısı tetiklemez. Önce M1.2 adımlarıyla veriyi senkronize edin, ardından:

```powershell
Invoke-RestMethod "http://127.0.0.1:8000/api/instruments/{instrument_id}/analysis"
```

- İndikatörler (ham OHLC üzerinde, `adj_close` kullanılmaz — [D-001](docs/DECISIONS.md#d-001-fiyat-düzeltme-politikası-auto_adjustfalse)): SMA 20/50/200, EMA 12/26/50, RSI 14 (Wilder), MACD 12/26/9, Bollinger Bands 20/2 (popülasyon standart sapması), ATR 14 (Wilder). Yöntemler snapshot içindeki `methods` alanında kayıtlıdır ([D-007](docs/DECISIONS.md#d-007-m2-teknik-analiz-motoru-yöntemleri)).
- `last_close`, saklı son günlük barın kapanışıdır (gün sonu/gecikmeli veri); canlı fiyat değildir.
- Veri yeterliliği: 0 barda `insufficient`, 1–199 barda `partial`, 200+ barda `sufficient`. Hazır olmayan indikatörler `null` döner ve `warnings` alanında kodlu uyarılar bulunur; yalnızca `1wk` barları varsa günlük analiz `insufficient` olur.
- Destek/direnç, son 250 günlük barda 5/5 pivot + tolerans kümelemesiyle bölge olarak hesaplanır; snapshot fiyata en yakın 3 destek ve 3 direnç bölgesini içerir.
- Snapshot (`schema_version: 1.0.0`), enstrüman kimliği, kaynak sağlayıcı, gecikme notu, yöntem/parametre kayıtları ve üretim zamanını taşır; ileride AI raporlarında aynı sözleşme kullanılacaktır.

### 6. Grafik Verisi Endpoint'i (M3)

Frontend grafiği, M2 snapshot'ından ayrı bir salt-okunur seri sözleşmesi kullanır ([D-008](docs/DECISIONS.md#d-008-m3-grafik-verisi-sözleşmesi-ve-frontend-grafik-mimarisi)). Endpoint provider çağırmaz ve DB'ye yazmaz; önce M1.2 adımlarıyla `1d` ve/veya `1wk` veriyi senkronize edin:

```powershell
Invoke-RestMethod "http://127.0.0.1:8000/api/instruments/{instrument_id}/chart-data?timeframe=1d&limit=500"
Invoke-RestMethod "http://127.0.0.1:8000/api/instruments/{instrument_id}/chart-data?timeframe=1wk&limit=500"
```

- `timeframe`: `1d` veya `1wk`; `limit`: 1–5000 (varsayılan 500).
- İndikatörler (SMA 20/50/200, EMA 12/26/50, RSI 14 Wilder, MACD 12/26/9, Bollinger 20/2) tüm saklı geçmişte hesaplanır, ardından son `limit` bar döndürülür. `series.*` dizileri `bars` ile aynı uzunluktadır; ısınma dönemleri `null`'dır.
- `bar_count` dönen bar, `history_bar_count` hesapta kullanılan tam geçmiş, `as_of_bar_date` son saklı bar tarihi, `last_close` son saklı kapanıştır (canlı fiyat değildir). `data_sufficiency` tam geçmişe göre hesaplanır ve `limit`'ten etkilenmez.
- `first_bar_date` dönen son `limit` diliminin ilk bar tarihidir; `as_of_bar_date` ve `last_close` ise tam geçmişin son barına aittir. `limit` küçültüldüğünde yalnız `first_bar_date` ve `bar_count` değişir.
- `warnings` kodları: veri yoksa `no_bars`; 200 bardan kısa geçmişte hazır olmayan göstergeler için `insufficient_bars_for_<gösterge>` (ör. `insufficient_bars_for_sma_200`); hiç destek/direnç bölgesi bulunamazsa `no_support_resistance_levels`. Uyarılar tam geçmişe ve `data_sufficiency` değerine göre üretilir, `limit`'ten bağımsızdır.
- Destek/direnç seçili timeframe'in son 250 barından hesaplanır; fiyata en yakın 3 destek + 3 direnç döner. Günlük (`1d`) sonuçları `/analysis` snapshot'ı ile parity testiyle doğrulanır.
- Boş veri HTTP 200 + boş `bars/series` + `insufficient` + `no_bars`; bilinmeyen enstrüman 404; geçersiz parametre 422; bozuk saklı veri 500.
- Haftalık grafik yalnızca saklı `1wk` barlarını kullanır; frontend resampling yapmaz. Haftalık veri yoksa UI Türkçe veri hazırlama adımlarını gösterir.

### 7. AI Analiz Raporları (M4)

Manuel tetiklemeli, doğrulanmış ve arşivlenebilir Türkçe AI raporları ([D-009](docs/DECISIONS.md#d-009-m4-gemini-ai-rapor-üretimi-doğrulama-ve-arşiv)):

```powershell
Copy-Item .env.example .env   # GEMINI_API_KEY ve GEMINI_MODEL doldurun (asla Git'e eklemeyin)
Invoke-RestMethod -Method Post "http://127.0.0.1:8000/api/instruments/{instrument_id}/ai-reports" -ContentType "application/json" -Body '{"timeframe":"1d"}'
Invoke-RestMethod -Method Post "http://127.0.0.1:8000/api/instruments/{instrument_id}/ai-reports" -ContentType "application/json" -Body '{"timeframe":"1d","force":true}'
Invoke-RestMethod "http://127.0.0.1:8000/api/instruments/{instrument_id}/ai-reports"
Invoke-RestMethod "http://127.0.0.1:8000/api/ai-reports/{report_id}"
```

- Rapor yalnızca saklı `1d` barlardan üretilir; sync veya piyasa sağlayıcısı çağrılmaz. v1'de `1wk` desteklenmez (422).
- Yeni rapor 201 (+ `Location`), aynı snapshot için reuse 200 (`reused: true`); `force=true` zorla yeniden üretir.
- Gemini'ye ham OHLCV gönderilmez; kompakt deterministik payload + SHA-256 hash kullanılır. Çıktı Pydantic + anlamsal doğrulamadan geçer; Markdown ve sabit risk uyarısı backend'de üretilir.
- Hatalar: 404 bulunamadı, 422 yetersiz veri, 409 eşzamanlı üretim, 503 yapılandırma/rate limit, 504 timeout, 502 sağlayıcı/geçersiz çıktı.
- Frontend'de chart workspace altında AI paneli: manuel üretim, loading, Türkçe hatalar, arşiv listesi/detayı, zorla yeniden üretim ve risk uyarısı.

### 8. Veritabanı Yedekleme (M5)

SQLite online backup ([D-010](docs/DECISIONS.md#d-010-m5-sqlite-yedekleme-aracı-ve-uçları)): uygulama çalışırken tutarlı yedek alır, `PRAGMA integrity_check` ile doğrular. Yedekler veritabanının yanındaki `backups/` dizinine `marketscope-<tarih>.db` olarak yazılır.

```powershell
cd backend
uv run python -m app.db.backup                 # CLI ile yedekle (JSON özet basar)
uv run python -m app.db.backup --output-dir ..\backups
Invoke-RestMethod -Method Post "http://127.0.0.1:8000/api/db/backup"
Invoke-RestMethod "http://127.0.0.1:8000/api/db/backups"
```

Geri yükleme: uygulamayı durdurup yedek dosyasını veritabanı dosyasıyla değiştirin; açmadan önce bütünlüğü `PRAGMA integrity_check` ile doğrulayın.

### 9. Test ve Kalite Kontrolleri
```powershell
cd backend
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

---

## Yerel Geliştirme Kurulumu (Frontend — M3/M4)

### Önkoşullar
- Node.js `>=20.19.0` (doğrulanan sürüm: `v24.10.0`) ve npm `>=10.0.0`

### 1. Ortam Dosyasını Hazırlama (Opsiyonel)
Varsayılan olarak Vite geliştirme sunucusu `/api` isteklerini `http://127.0.0.1:8000` adresindeki FastAPI backend'ine proxy ile yönlendirir (`CORS` ayarı gerekmez). Farklı bir adres kullanmak için:
```powershell
Copy-Item frontend/.env.example frontend/.env
```

### 2. Bağımlılıkları Kurma
```powershell
cd frontend
npm install
```

### 3. Geliştirme Sunucusunu Başlatma
Önce backend'i `http://127.0.0.1:8000` üzerinde başlatın, ardından ayrı terminalde:
```powershell
cd frontend
npm run dev
```
Tarayıcı adresi: `http://127.0.0.1:5173`

Grafik çalışma alanı: enstrüman seçimi (`sembol · borsa · para birimi`), günlük/haftalık geçiş, mum + hacim, SMA 20/50/200, EMA 12/26/50, Bollinger, destek/direnç bölgeleri, RSI ve MACD panelleri. Tüm indikatör ve S/R değerleri backend'den gelir; frontend hesap yapmaz. Veri yoksa Türkçe empty state M1.2 veri hazırlama adımlarını gösterir. Lightweight Charts lisans atıfı `frontend/NOTICE` ve arayüz altbilgisinde yer alır.

### 4. Test, Lint, Type-Check ve Build
```powershell
cd frontend
npm test
npm run lint
npm run typecheck
npm run build
```
