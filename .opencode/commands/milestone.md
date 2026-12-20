---
description: Belirtilen veya sıradaki milestone'u minimum keşifle uygula
---

Hedef milestone: $ARGUMENTS

Aşağıdaki adımları izle:

1. `docs/STATUS.md` ve `docs/ROADMAP.md` içinden yalnızca ilgili milestone kapsamını, kabul kriterlerini ve test gereksinimlerini belirle. Argüman verilmemişse `ROADMAP.md` içindeki sıradaki (tamamlanmamış) milestone'u seç ve kısa planını sun; büyük şema/mimari değişikliği varsa uygulamaya başlamadan önce kullanıcı onayı al.
2. Yalnızca gerektiği kadar `docs/PRODUCT_BRIEF.md` ve `docs/DECISIONS.md` içindeki ilgili bölümleri oku. Önceki milestone'ların tamamını tekrar inceleme.
3. Yalnızca hedefle ilgili modüllerin kaynak kodlarını ve testlerini hedefli keşfet (önce dizin/modül yapısı, sonra gerekli dosyalar; grep ve kısmi okuma kullan). İlgisiz klasörleri veya `.venv`, `node_modules`, `dist`, `build`, DB/yedek, log ve büyük veri dosyalarını tarama.
4. Uygulamayı mevcut mimari, desenler ve onaylı kararlarla uyumlu biçimde yap. Kullanıcı değişikliklerini koru; kapsam dışı refactor yapma.
5. İlgili testleri ve gerekli regresyon testlerini çalıştır. Backend değiştiyse `uv run ruff check .` + `uv run pytest`; frontend değiştiyse `npx tsc --noEmit`, lint ve `npm test` (gerekirse build). Test atlama/gevşetme yok; çıktının yalnızca hata ve özetini raporla.
6. Dokümantasyonu güncelle: `docs/STATUS.md` (tamamlanan iş, gerçek test sonuçları, sıradaki iş), gerekiyorsa `docs/ROADMAP.md`, `docs/DECISIONS.md` ve `docs/ARCHITECTURE.md`. Gelecekteki oturum için kısa devir özeti bırak.
7. Commit veya push yapma. Kullanıcı DB'sine (`backend/data/marketscope.db`) ve `.env` dosyasına dokunma; zorunlu DB işlemi varsa önce onay al.
8. Tamamlanma raporu ver: değişen dosyalar, çalıştırılan gerçek komut/test sonuçları, karşılanan kabul kriterleri, açık kalan işler ve önerilen Conventional Commit mesajı.
