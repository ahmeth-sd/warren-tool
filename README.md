# MarketScope AI

Kişisel kullanım için **local-first** yatırım araştırma ve teknik analiz uygulaması.

- Mimari ve dokümantasyon: [ARCHITECTURE.md](docs/ARCHITECTURE.md)
- Ürün kararları (ADR): [DECISIONS.md](docs/DECISIONS.md)
- Yol haritası: [ROADMAP.md](docs/ROADMAP.md)
- Güncel durum: [STATUS.md](docs/STATUS.md)

---

## Yerel Geliştirme Kurulumu (Backend — M0.1b)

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

### 3. Backend Sunucusunu Başlatma
```powershell
cd backend
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Sağlık kontrolleri:
- Liveness: `http://127.0.0.1:8000/api/health`
- Readiness (DB): `http://127.0.0.1:8000/api/health/ready`

### 4. Test ve Kalite Kontrolleri
```powershell
cd backend
uv run pytest
uv run ruff check .
uv run ruff format --check .
```
