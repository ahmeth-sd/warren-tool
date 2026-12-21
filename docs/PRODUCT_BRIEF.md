# MarketScope AI — Ürün Tanımı (Product Brief)

## 1. Vizyon ve Amaç
MarketScope AI, tek kullanıcı için yerel bilgisayarda (`localhost`) çalışan, **local-first** bir yatırım araştırma ve teknik analiz uygulamasıdır. Küresel hisse senetleri ve ETF'lerin tarihsel fiyat verilerini saklar, deterministik teknik analiz üretir ve bu doğrulanmış analiz verisini Gemini API aracılığıyla anlaşılır Türkçe araştırma raporlarına dönüştürür.

## 2. Temel İlkeler
- **Kapsam Dışı Olanlar:** Otomatik alım-satım, emir iletimi, broker entegrasyonu, bulut backend, çoklu kullanıcı yönetimi, canlı WebSocket fiyat akışı, yatırım tavsiyesi/uygunluk skoru/getiri vaadi ve otomatik AI tetikleme **yoktur**.
- **Dil:** Kullanıcı arayüzü ve yapay zekâ raporları **Türkçe**dir.
- **Veri Tazeliği:** Gün sonu (EOD) ve gecikmeli piyasa verileri yeterlidir.
- **Deterministik Analiz + Güvenilir AI:** Hesaplamalar Python'da yapılır; LLM yalnızca doğrulanmış sayısal özeti yorumlar, fiyat veya seviye uydurmaz.
- **Kişisel Veri Sınırı:** Varsayılan olarak AI promptlarına API anahtarı veya kişisel broker/bakiye bilgisi gönderilmez. Tek istisna, M9.2'nin her istekte kullanıcı önizlemesi ve açık onayı zorunlu, veri-minimizasyonlu portföy + yatırımcı profili değerlendirmesidir (bkz. [D-026](DECISIONS.md#d-026-m92-onaylı-veri-minimizasyonlu-portföy--profil-ai-değerlendirmesi-onaylandı-uygulanmadı)): varsayılan olarak yalnız dağılım oranları/getiri yüzdeleri ve yapılandırılmış alanlar gönderilir; mutlak tutarlar ve serbest metinler yalnızca kullanıcı seçerse eklenir; hesap/broker adları, işlem notları ve ham işlem defteri her zaman hariçtir.

## 3. MVP Özellikleri
1. Çoklu borsa/para birimi duyarlı enstrüman yönetimi ve takip listesi (watchlist); günlük/haftalık trend, RSI, SMA ilişkisi, destek/direnç ve veri tazeliğini tek panelde özetleyen yatırımcı panosu (arama/filtre/sıralama, ekleme/çıkarma/sıralama, manuel ve toplu veri yenileme).
2. Sağlayıcıdan tarihsel OHLCV çekme, doğrulama, yerel SQLite'ta önbellekleme ve manuel yenileme.
3. Günlük (`1d`) ve haftalık (`1wk`) zaman aralıklarında TradingView Lightweight Charts 5.x ile interaktif mum grafikleri.
4. Teknik indikatörler: SMA, EMA, RSI, MACD, Bollinger Bands, ATR.
5. Otomatik destek/direnç bölgeleri tespiti.
6. Yapılandırılmış teknik analiz özeti (backend tarafından üretilen kompakt snapshot).
7. Kullanıcının manuel talebiyle Gemini üzerinden Türkçe araştırma raporu üretimi.
8. Üretilen raporların zaman damgası ve veri snapshot'ı ile arşivlenmesi ve yeniden görüntülenmesi.
9. Çok para birimli portföy yönetimi (M8): hesap ve işlem defteri (alış/satış/transfer/para yatırma-çekme/ücret/temettü), ağırlıklı ortalama maliyet, fiyat ve kur etkisi ayrıştırmalı gerçekleşmiş/gerçekleşmemiş K/Z, manuel varlık ve salt-eklemeli değerleme geçmişi, güncel/geçmiş döviz kurlarının ayrı tutulması, eksik fiyat/kur için tahmin yerine açık uyarı.
10. Yatırımcı profili ve karar günlüğü (M9.1): beş alanlı profil (risk toleransı, yatırım ufku, likidite ihtiyacı, hedefler, kısıtlar) ve salt-eklemeli revizyon geçmişi; alım anında, sonrasında veya görüş değiştiğinde eklenebilen opsiyonel karar günlüğü (gerekçe, beklenti, opsiyonel gözden geçirme tarihi, açık/kapalı durumu, revizyon geçmişi); yalnızca `/investor` sayfasında gösterilen, hedef bazlı deterministik bağlamsal sorular (tek seferde en fazla bir soru; 7 gün erteleme veya koşul değişene kadar reddetme; kapatma anahtarı).
11. Portföy ve yatırımcı profili bağlamlı AI değerlendirmesi (M9.2, planlandı): yalnızca kullanıcının açık onayıyla ve önizlemede gördüğü minimize edilmiş bağlamla çalışan, tavsiye vermeyen ayrı değerlendirme raporu; onaylanan payload ve rapor arşivlenir, kullanıcı kaydı silebilir.

## 4. Başlangıç Enstrüman Kataloğu

Ticker tek başına benzersiz değildir; aynı sembol farklı borsalarda ve para birimlerinde işlem görebilir. Her kayıt `(symbol, exchange, currency)` ve doğrulanmış `provider_symbol` ile tanımlanır.

| Symbol | Exchange | Currency | Varlık Türü *(Tahmini)* | `yfinance` Provider Symbol | Durum |
| :--- | :--- | :--- | :--- | :--- | :--- |
| VWRA | LSE | USD | ETF | `PENDING VALIDATION` | Doğrulama bekliyor |
| VUAA | LSE | USD | ETF | `PENDING VALIDATION` | Doğrulama bekliyor |
| SMH | NASDAQ | USD | ETF | `PENDING VALIDATION` | Doğrulama bekliyor |
| VWCE | XETRA | EUR | ETF | `PENDING VALIDATION` | Doğrulama bekliyor |
| CSPX | LSE | USD | ETF | `PENDING VALIDATION` | Doğrulama bekliyor |
| SPY | NYSE Arca | USD | ETF | `PENDING VALIDATION` | Doğrulama bekliyor |
| QQQ | NASDAQ | USD | ETF | `PENDING VALIDATION` | Doğrulama bekliyor |
| NVDA | NASDAQ | USD | Hisse | `PENDING VALIDATION` | Doğrulama bekliyor |
| AAPL | NASDAQ | USD | Hisse | `PENDING VALIDATION` | Doğrulama bekliyor |
| MSFT | NASDAQ | USD | Hisse | `PENDING VALIDATION` | Doğrulama bekliyor |

> **Kural:** Hiçbir sağlayıcı sembolü M1 aşamasında metadata ve tarihsel veriyle doğrulanmadan aktif senkronizasyona açılmayacaktır (bkz. [D-005](DECISIONS.md#d-005-vwce-ve-enstrüman-sembol-eşlemesi)).

## 5. Tipik Kullanıcı Akışı
1. Yatırımcı panelinde takip listesini inceler; enstrüman ekler/çıkarır/sıralar, verileri manuel veya toplu yeniler ve bir enstrümanın grafik detayına geçer.
2. `1d` / `1wk` mum grafiğini, indikatörleri ve otomatik destek/direnç bölgelerini inceler; gerekirse veriyi manuel yeniler (M6 ile 12 provider-native timeframe kullanılabilir).
3. Sağ panelde Python tarafından hesaplanmış sayısal teknik özeti görür.
4. İsterse **"AI Raporu Oluştur"** ile mevcut doğrulanmış snapshot üzerinden Türkçe analiz raporu alır; önceki raporları arşivden karşılaştırır.
5. **Portföy** sayfasında hesaplarını ve işlem defterini (alış/satış, transfer, para yatırma/çekme, ücret, temettü) yönetir; çok para birimli pozisyonları, manuel varlıkları (altın, PPF vb.) ve değerleme geçmişini kaydeder; gerçekleşmiş/gerçekleşmemiş K/Z'yi fiyat ve kur etkisiyle ayrıştırılmış, eksik veriler tahmin edilmeden görüntüler.
6. **Yatırımcı** sayfasında profilini düzenleyebilir ya da kısa bir öz-değerlendirme ile güncelleyebilir, istediği kararların gerekçe ve beklentilerini revizyon geçmişiyle kaydedebilir; yalnızca bu sayfada gösterilen bağlamsal bir soruyu yanıtlayabilir, 7 gün erteleyebilir, koşul değişene kadar reddedebilir veya tüm soruları kapatabilir. M9.2 ile istediğinde önizleyip açıkça onayladığı minimize edilmiş portföy/profil bağlamıyla AI değerlendirmesi alabilir.
