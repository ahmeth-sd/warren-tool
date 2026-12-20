---
description: Milestone devrini hazırla; dokümanları güncelle ve sonraki oturum özeti ver
---

Mevcut milestone için temiz bir devir hazırla. Aşağıdaki adımları izle:

1. Gerçekten yapılan değişiklikleri ve test sonuçlarını doğrula: `git status --short`, `git diff --stat` ve ilgili diff'leri incele; çalıştırılmış test/lint sonuçlarını esas al, eksik veya başarısız testleri başarılı gösterme. Doğrulaması eksik ilgili test varsa yalnızca gerekli olanları çalıştır ve çıktının hata/özetini raporla.
2. `docs/STATUS.md` dosyasını gerçek duruma göre güncelle: tamamlanan iş, gerçek test/lint sonuçları, açık kalan işler ve sonraki adım. Kullanıcı değişikliklerini koru.
3. `docs/ROADMAP.md` içinde ilgili milestone'u tamamlandı olarak işaretle ve kapsam/kabul kriterlerinde gerçekleşen sapmaları işle.
4. Gerekiyorsa `docs/DECISIONS.md` ve `docs/ARCHITECTURE.md` dosyalarını güncelle; gereksiz doküman değişikliği yapma.
5. Tamamlanmamış işleri ve bilinen riskleri açıkça listele.
6. Yeni oturumun okuyacağı kısa bir "Sonraki Adım / Devir Özeti" oluştur (mevcut aşama, çalışma ağacı durumu, sıradaki iş, dikkat edilecek kararlar); bunu `docs/STATUS.md` içindeki sıradaki görev bölümüne özet olarak yansıt ve yanıtında da göster.
7. Kullanıcı değişikliklerini ve commit durumunu koru; commit veya push yapma.
8. Sonuçta değişen dosyaları, gerçek test sonuçlarını, açık işleri ve devir özetini raporla.
