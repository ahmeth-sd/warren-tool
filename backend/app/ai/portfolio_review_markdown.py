"""Deterministic Turkish markdown rendering for M9.2 portfolio reviews.

The model never writes markdown.  All text is escaped and the backend adds a
fixed disclaimer so a later markdown/HTML viewer cannot execute injected markup.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.ai.portfolio_review_schema import PortfolioReviewContent

PORTFOLIO_REVIEW_DISCLAIMER = (
    "> **Yatırım riski uyarısı:** Bu değerlendirme yalnızca kullanıcının açıkça onayladığı "
    "minimize portföy, yatırımcı profili ve karar bağlamına dayanan bilgilendirici bir "
    "yorumdur. Yatırım tavsiyesi, uygunluk puanı, alım-satım emri, hedef getiri veya "
    "getiri garantisi değildir. Kararlarınızdan yalnızca siz sorumlusunuz."
)


def render_portfolio_review_markdown(
    content: PortfolioReviewContent,
    payload: dict[str, Any],
    *,
    model_name: str,
    provider_name: str,
    prompt_version: str,
    consent_confirmed_at: datetime,
) -> str:
    """Render a validated M9.2 review into stable, escaped Turkish markdown."""
    reporting_currency = _clean(str(payload.get("reporting_currency") or "—"))
    lines: list[str] = [
        "# Portföy ve Yatırımcı Profili AI Değerlendirmesi",
        "",
        f"- **Başlık:** {_clean(content.headline)}",
        f"- **Raporlama para birimi:** {reporting_currency}",
        f"- **Sağlayıcı:** {_clean(provider_name)}",
        f"- **Model:** {_clean(model_name)}",
        f"- **Prompt sürümü:** {_clean(prompt_version)}",
        f"- **Onay zamanı (UTC):** {_format_datetime(consent_confirmed_at)}",
        "",
        "## Yönetici Özeti",
        "",
        _clean(content.executive_summary),
        "",
        "## Portföy Yapısı",
        "",
        _clean(content.portfolio_observations),
        "",
        "## Profil Değerlendirmesi",
        "",
        _clean(content.profile_considerations),
        "",
        "## Karar Bağlamı",
        "",
        _clean(content.decision_context),
        "",
        "## Bilgi Boşlukları",
        "",
    ]
    if content.information_gaps:
        lines.extend(f"- {_clean(item)}" for item in content.information_gaps)
    else:
        lines.append("Belirgin bir bilgi boşluğu belirtilmedi.")
    lines.extend(
        [
            "",
            "## Veri Kalitesi ve Sınırlamalar",
            "",
            _clean(content.limitations)
            if content.limitations
            else "Belirgin ek sınırlama belirtilmedi.",
            "",
            "## Onaylanan Bağlam",
            "",
            f"- **Rapor şeması:** {_clean(content.schema_version)}",
            f"- **Dil:** {_clean(content.language)}",
            f"- **Açık karar sayısı (toplam):** {payload.get('decisions_total_open', 0)}",
            "- **Kararlar kırpıldı:** "
            + ("Evet" if payload.get("decisions_truncated") else "Hayır"),
            "",
            PORTFOLIO_REVIEW_DISCLAIMER,
            "",
        ]
    )
    return "\n".join(lines)


def _clean(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").strip()


def _format_datetime(value: datetime) -> str:
    return value.strftime("%d.%m.%Y %H:%M")


__all__ = ["PORTFOLIO_REVIEW_DISCLAIMER", "render_portfolio_review_markdown"]
