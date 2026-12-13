---
name: task-execution
description: Use when executing any implementation task in MarketScope AI (M0-M5) to enforce scoped reading, test/lint verification, STATUS updates, and user approval gates.
---

# MarketScope AI Görev Yürütme Akışı

1. **Bağlam Yükle:** Yalnızca `docs/STATUS.md`, ilgili `docs/ARCHITECTURE.md` bölümü ve görevin dokunacağı 2–4 dosyayı oku. Gereksiz dizin taraması yapma.
2. **Karar Kontrolü:** Değişiklik `docs/DECISIONS.md` ile çelişiyorsa dur ve kullanıcıya bildir; çelişmiyorsa kararları yeniden tartışma.
3. **API Doğrulaması:** Yalnızca sürümü/API'si belirsiz kütüphaneler (`lightweight-charts` 5.x, `google-genai` vb.) için `docs/AI_TOOLS.md` kurallarına uyarak Context7 çağır.
4. **Uygula ve Doğrula:**
   - Backend değiştiyse: `uv run ruff check .` ve `uv run pytest`
   - Frontend değiştiyse: `npx tsc --noEmit` ve `npm test`
5. **Kapanış:** Yeni karar varsa `docs/DECISIONS.md`'ye ekle, `docs/STATUS.md`'yi güncelle, değişen dosyaları ve gerçek test sonuçlarını raporla, commit öner ve kullanıcı onayını bekle.
