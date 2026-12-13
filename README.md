# MarketScope AI

Kişisel kullanım için **local-first** yatırım araştırma ve teknik analiz uygulaması.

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

### 4. Backend Sunucusunu Başlatma
```powershell
cd backend
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Sağlık kontrolleri:
- Liveness: `http://127.0.0.1:8000/api/health`
- Readiness (DB): `http://127.0.0.1:8000/api/health/ready`

### 5. Test ve Kalite Kontrolleri
```powershell
cd backend
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

---

## Yerel Geliştirme Kurulumu (Frontend — M0.2)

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

### 4. Test, Lint, Type-Check ve Build
```powershell
cd frontend
npm test
npm run lint
npm run typecheck
npm run build
```
