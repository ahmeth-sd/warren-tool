---
description: Kullanıcı değişiklikleri ve ilgili modüller için salt okunur denetim yap
---

Salt okunur bir kod ve kalite denetimi yap. Kapsam (opsiyonel): $ARGUMENTS

Kurallar:
- Yalnızca kullanıcının değişikliklerini ve ilgili modülleri incele; gereksiz tam proje taraması yapma. Önce `git status --short`, `git diff --stat` ve ilgili dosyalar için `git diff` kullan; gerekirse ilgili kaynak/test dosyalarını hedefli oku.
- Değişikliklerin kapsamını, mevcut mimari sınırları ve `docs/DECISIONS.md` kararlarıyla uyumunu kontrol et.
- İlgili testleri/lint kontrollerini gerektiği kadar çalıştır ve gerçek sonuçları aktar; test çıktısının tamamını değil hata ve özetini göster. Başarısız testi başarılı gösterme.
- Bulguları **Kritik**, **Major**, **Minor** olarak ayır; her bulgu için dosya ve satır referansı, kısa kanıt ve öneri ver.
- Kod veya dokümantasyon dosyalarını değiştirme, commit/push yapma, DB'ye yazma. Yalnızca denetim raporu döndür.
