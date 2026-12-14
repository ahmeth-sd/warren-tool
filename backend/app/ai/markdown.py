"""Deterministic Turkish markdown rendering from validated report JSON.

The LLM never writes markdown: this renderer is the only source of
``ai_reports.report_markdown``.  Text is escaped so a later markdown/HTML
viewer cannot execute injected markup.
"""

from __future__ import annotations

from app.ai.schema import AIReportContent, EvidenceItem, PriceReference, Scenario
from app.analysis.snapshot import TechnicalAnalysisSnapshot

DISCLAIMER = (
    "> **Yatırım riski uyarısı:** Bu rapor yalnızca doğrulanmış geçmiş verilerden "
    "üretilmiş bilgilendirici bir teknik analiz yorumudur. Yatırım tavsiyesi, alım-satım "
    "emri veya getiri garantisi değildir. Geçmiş performans geleceği garanti etmez; "
    "kararlarınızdan yalnızca siz sorumlusunuz."
)

DIRECTION_LABELS = {
    "up": "Yukarı",
    "down": "Aşağı",
    "sideways": "Yatay",
    "unclear": "Belirsiz",
    "strengthening": "Güçleniyor",
    "weakening": "Zayıflıyor",
    "mixed": "Karışık",
    "low": "Düşük",
    "normal": "Normal",
    "elevated": "Yüksek",
}

KIND_LABELS = {
    "support": "Destek",
    "resistance": "Direnç",
    "last_close": "Son kapanış",
    "indicator": "Gösterge",
}


def render_report_markdown(
    content: AIReportContent,
    snapshot: TechnicalAnalysisSnapshot,
    *,
    model_name: str,
    provider_name: str,
    prompt_version: str,
) -> str:
    """Render a validated report into a stable, human-readable Turkish markdown."""
    lines: list[str] = [
        f"# {_clean(snapshot.symbol)} — AI Teknik Analiz Raporu",
        "",
        f"- **Borsa:** {_clean(snapshot.exchange)}",
        f"- **Para birimi:** {_clean(snapshot.currency)}",
        f"- **Zaman dilimi:** {snapshot.timeframe}",
        f"- **Veri tarihi:** {_date(content.as_of_bar_date)}",
        f"- **Son kapanış:** {_money(snapshot.last_close, snapshot.currency)}",
        f"- **Sağlayıcı / model:** {_clean(provider_name)} / {_clean(model_name)}",
        f"- **Prompt sürümü:** {_clean(prompt_version)}",
    ]
    if snapshot.data_delay_note:
        lines.append(f"- **Veri notu:** {_clean(snapshot.data_delay_note)}")
    lines.extend(["", f"## {_clean(content.headline)}", ""])

    lines.extend(["## Genel Değerlendirme", "", _clean(content.overall_view), ""])
    lines.extend(
        _assessment_section(
            "Trend Analizi", content.trend.direction, content.trend.summary, content.trend.evidence
        )
    )
    lines.extend(
        _assessment_section(
            "Momentum Analizi",
            content.momentum.direction,
            content.momentum.summary,
            content.momentum.evidence,
        )
    )
    lines.extend(
        _assessment_section(
            "Volatilite Değerlendirmesi",
            content.volatility.regime,
            content.volatility.summary,
            content.volatility.evidence,
        )
    )

    lines.extend(
        ["## Destek ve Direnç Değerlendirmesi", "", _clean(content.support_resistance.summary), ""]
    )
    lines.extend(_reference_list("Destek bölgeleri", content.support_resistance.key_supports))
    lines.extend(_reference_list("Direnç bölgeleri", content.support_resistance.key_resistances))

    lines.extend(_evidence_section("Olumlu Sinyaller", content.positive_signals))
    lines.extend(_evidence_section("Riskler", content.risks))
    lines.extend(_evidence_section("Çelişen Sinyaller", content.conflicting_signals))

    lines.extend(["## Olası Senaryolar", ""])
    for scenario in content.scenarios:
        lines.extend(_scenario_block(scenario))
    lines.append("")

    lines.extend(["## Sonuç", "", _clean(content.conclusion), ""])

    if content.data_limitations:
        lines.extend(["## Veri Sınırlamaları", "", _clean(content.data_limitations), ""])

    lines.extend([DISCLAIMER, ""])
    return "\n".join(lines).strip() + "\n"


def _assessment_section(
    title: str,
    value: str,
    summary: str,
    evidence: list[EvidenceItem],
) -> list[str]:
    label = DIRECTION_LABELS.get(value, value)
    lines = [f"## {title}", "", f"**Yön:** {label}", "", _clean(summary), ""]
    if evidence:
        lines.append("**Dayanaklar:**")
        for item in evidence:
            lines.append(f"- **{_clean(item.title)}:** {_clean(item.detail)}")
        lines.append("")
    return lines


def _reference_list(title: str, references: list[PriceReference]) -> list[str]:
    if not references:
        return [f"**{title}:** Belirgin bir bölge belirtilmedi.", ""]
    lines = [f"**{title}:**"]
    for reference in references:
        kind = KIND_LABELS.get(reference.kind, reference.kind)
        lines.append(f"- {kind} · {_clean(reference.label)}: {_format_number(reference.level)}")
    lines.append("")
    return lines


def _evidence_section(title: str, items: list[EvidenceItem]) -> list[str]:
    lines = [f"## {title}", ""]
    if not items:
        lines.extend(["Belirgin bir sinyal belirtilmedi.", ""])
        return lines
    for item in items:
        lines.append(f"- **{_clean(item.title)}:** {_clean(item.detail)}")
    lines.append("")
    return lines


def _scenario_block(scenario: Scenario) -> list[str]:
    lines = [
        f"### {_clean(scenario.name)}",
        f"- **Koşul:** {_clean(scenario.condition)}",
        f"- **Beklenen davranış:** {_clean(scenario.expected_behavior)}",
    ]
    if scenario.invalidation:
        lines.append(f"- **Geçersizlik:** {_clean(scenario.invalidation)}")
    lines.append("")
    return lines


def _clean(value: str) -> str:
    """Escape HTML control characters in untrusted model text."""
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").strip()


def _format_number(value: float) -> str:
    formatted = f"{value:,.2f}"
    return formatted.replace(",", "X").replace(".", ",").replace("X", ".")


def _money(value: float | None, currency: str) -> str:
    if value is None:
        return "—"
    return f"{_format_number(value)} {currency}"


def _date(value) -> str:
    return value.strftime("%d.%m.%Y")
