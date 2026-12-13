---
name: verify-market-symbol
description: Use when adding or validating an equity or ETF symbol mapping (such as VWCE on XETRA or LSE ETFs) in MarketScope AI to confirm exchange, currency, provider symbol, and split/dividend behavior.
---

# Enstrüman ve Sağlayıcı Sembolü Doğrulama

1. **Kimlik Ayrımı:** Hiçbir enstrümanı tek başına ticker ile kaydetme; `(symbol, exchange, currency)` üçlüsünü temel al.
2. **Sağlayıcı Sorgusu:** Hedef sağlayıcıdan (`yfinance`) `auto_adjust=False` ile metadata ve kısa tarihsel OHLCV + `Adj Close` örneği çek.
3. **Çapraz Kontrol:**
   - Dönen `currency` değeri beklenen para birimiyle (`USD` / `EUR`) eşleşiyor mu?
   - Dönen borsa / saat dilimi beklenen `exchange` ile (`LSE`, `XETRA`, `NASDAQ`, `NYSE Arca`) tutarlı mı?
   - Yakın tarihli fiyat ve hacim verisi gerçekçi ve boşluksuz mu?
4. **Kayıt Kuralı:** Doğrulanamayan eşlemeyi `is_verified=False` olarak bırak; aktif veri senkronizasyonuna açma.
