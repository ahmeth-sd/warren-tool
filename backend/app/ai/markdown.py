"""Deterministic Turkish markdown rendering from validated report JSON.

The LLM never writes markdown: this renderer is the only source of
``ai_reports.report_markdown``.  Text is escaped so a later markdown/HTML
viewer cannot execute injected markup.  M4.1 renders the investor-oriented
multi-timeframe report (schema ``2.0.0``); legacy v1 reports keep their
original section layout so archived reports remain readable.
"""

from __future__ import annotations

from app.ai.schema import (
    AIReportContent,
    DataQualityReport,
    EvidenceItem,
    HorizonAssessment,
    LegacyAIReportContent,
    LegacyScenario,
    PriceReference,
    PriceReferenceV2,
    ScenarioV2,
    StoredAIReportContent,
)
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

OUTLOOK_LABELS = {
    "positive": "Pozitif",
    "neutral": "Nötr",
    "negative": "Negatif",
    "insufficient_data": "Veri yetersiz",
}

KIND_LABELS = {
    "support": "Destek",
    "resistance": "Direnç",
    "last_close": "Son kapanış",
    "indicator": "Gösterge",
}

TIMEFRAME_LABELS = {"1d": "Günlük (1d)", "1wk": "Haftalık (1wk)"}
RELIABILITY_LABELS = {"low": "Düşük", "medium": "Orta", "high": "Yüksek"}
SUFFICIENCY_LABELS = {
    "sufficient": "Yeterli",
    "partial": "Kısmi",
    "insufficient": "Yetersiz",
}
INDICATOR_LABELS = {
    "sma_20": "SMA 20",
    "sma_50": "SMA 50",
    "sma_200": "SMA 200",
    "ema_12": "EMA 12",
    "ema_26": "EMA 26",
    "rsi_14": "RSI 14",
    "macd_line": "MACD çizgisi",
    "macd_signal": "MACD sinyal çizgisi",
    "macd_histogram": "MACD histogramı",
    "bollinger_basis": "Bollinger orta bandı",
    "bollinger_upper": "Bollinger üst bandı",
    "bollinger_lower": "Bollinger alt bandı",
    "atr_14": "ATR 14",
}
WARNING_LABELS = {
    "stale_daily_data": "Günlük veri gecikmiş görünüyor.",
    "stale_weekly_data": "Haftalık veri gecikmiş görünüyor.",
    "incomplete_bars_excluded": "Tamamlanmamış barlar analizden dışlandı.",
    "weekly_data_unavailable": "Haftalık (1wk) veri mevcut değil.",
    "insufficient_weekly_history_for_long_term": (
        "Uzun vadeli değerlendirme için yeterli haftalık geçmiş bulunmuyor."
    ),
}


def render_report_markdown(
    content: StoredAIReportContent,
    snapshot: TechnicalAnalysisSnapshot,
    *,
    model_name: str,
    provider_name: str,
    prompt_version: str,
) -> str:
    """Render a validated report into a stable, human-readable Turkish markdown."""
    if isinstance(content, LegacyAIReportContent):
        return _render_legacy(
            content,
            snapshot,
            model_name=model_name,
            provider_name=provider_name,
            prompt_version=prompt_version,
        )
    return _render_v2(
        content,
        snapshot,
        model_name=model_name,
        provider_name=provider_name,
        prompt_version=prompt_version,
    )


# --- M4.1 (v2) renderer ---------------------------------------------------


def _render_v2(
    content: AIReportContent,
    snapshot: TechnicalAnalysisSnapshot,
    *,
    model_name: str,
    provider_name: str,
    prompt_version: str,
) -> str:
    dq = content.data_quality
    timeframes = ", ".join(dq.timeframes_used) or "1d"
    lines: list[str] = [
        f"# {_clean(snapshot.symbol)} — AI Teknik Analiz Raporu",
        "",
        f"- **Borsa:** {_clean(snapshot.exchange)}",
        f"- **Para birimi:** {_clean(snapshot.currency)}",
        f"- **Kullanılan zaman dilimleri:** {timeframes}",
        f"- **Son tamamlanmış veri tarihi:** {_date(content.as_of_bar_date)}",
        f"- **Rapor üretim tarihi:** {_date(dq.report_generated_date)}",
        f"- **Son kapanış:** {_money(snapshot.last_close, snapshot.currency)}",
        f"- **Veri kaynağı:** {_clean(dq.data_source or snapshot.source_provider or '—')}",
        f"- **Sağlayıcı / model:** {_clean(provider_name)} / {_clean(model_name)}",
        f"- **Prompt sürümü:** {_clean(prompt_version)}",
        f"- **Rapor şema sürümü:** {_clean(content.schema_version)}",
    ]
    if snapshot.data_delay_note:
        lines.append(f"- **Veri notu:** {_clean(snapshot.data_delay_note)}")
    if dq.data_gap_note:
        lines.append(f"- **Veri tarihi / rapor tarihi farkı:** {_clean(dq.data_gap_note)}")

    lines.extend(
        [
            "",
            "## Yönetici Özeti",
            "",
            f"**{_clean(content.headline)}**",
            "",
            _clean(content.executive_summary),
            "",
            f"**Genel teknik görünüm:** {OUTLOOK_LABELS[content.overall_technical_outlook]}",
            "",
        ]
    )

    lines.extend(["## Vade Bazlı Görünüm", ""])
    lines.extend(_horizon_section("Kısa Vade", "1d", content.time_horizon_analysis.short_term))
    lines.extend(_horizon_section("Orta Vade", "1wk", content.time_horizon_analysis.medium_term))
    lines.extend(_horizon_section("Uzun Vade", "1wk", content.time_horizon_analysis.long_term))

    lines.extend(["## Gösterge Yorumları", ""])
    if not content.indicator_interpretation:
        lines.extend(["Yeterli/geçerli gösterge değeri bulunmadığı için yorum eklenmedi.", ""])
    else:
        for item in content.indicator_interpretation:
            label = INDICATOR_LABELS.get(item.indicator, item.indicator)
            lines.append(
                f"- **{TIMEFRAME_LABELS[item.timeframe]} · {label}** "
                f"(`{_format_number(item.value)}`): **{_clean(item.state)}** — "
                f"{_clean(item.meaning)} Uyum/çelişki: {_clean(item.consistency)}"
            )
        lines.append("")

    sr = content.support_resistance_analysis
    lines.extend(["## Destek ve Direnç Analizi", "", _clean(sr.summary), ""])
    lines.extend(_sr_list_v2("Destek bölgeleri", sr.supports, snapshot.currency))
    lines.extend(_sr_list_v2("Direnç bölgeleri", sr.resistances, snapshot.currency))

    lines.extend(["## Senaryolar", ""])
    for label, scenario in (
        ("Olumlu Senaryo", content.scenarios.bullish),
        ("Ana Senaryo", content.scenarios.base),
        ("Olumsuz Senaryo", content.scenarios.bearish),
    ):
        lines.extend(_scenario_block_v2(label, scenario, snapshot.currency))

    lines.extend(["## İzleme Listesi", ""])
    for item in content.watchlist:
        suffix = ""
        if item.reference is not None:
            suffix = f" Referans: {_reference_v2(item.reference, snapshot.currency)}."
        lines.append(f"- **{_clean(item.title)}:** {_clean(item.detail)}{suffix}")
    lines.append("")

    lines.extend(["## Veri Kalitesi ve Sınırlamalar", ""])
    lines.extend(_data_quality_block(dq, content.limitations))

    lines.extend([DISCLAIMER, ""])
    return "\n".join(lines).strip() + "\n"


def _horizon_section(title: str, timeframe: str, item: HorizonAssessment) -> list[str]:
    return [
        f"### {title} ({timeframe})",
        "",
        f"**Görünüm:** {OUTLOOK_LABELS[item.outlook]}",
        "",
        f"**Ne görüyoruz?** {_clean(item.what_we_see)}",
        "",
        f"**Bunun yatırımcı açısından anlamı nedir?** {_clean(item.investor_meaning)}",
        "",
        f"**Görünümü ne değiştirebilir?** {_clean(item.what_could_change)}",
        "",
    ]


def _sr_list_v2(title: str, items: list, currency: str) -> list[str]:
    if not items:
        return [f"**{title}:** Belirgin bir bölge belirtilmedi.", ""]
    lines = [f"**{title}:**"]
    for item in items:
        distance = _format_signed_pct(item.distance_pct)
        lines.append(
            f"- {TIMEFRAME_LABELS[item.timeframe]} · **{_clean(item.label)}**: "
            f"{_format_number(item.level)} {currency} (son kapanışa uzaklık: {distance}) — "
            f"{_clean(item.significance)} Kırılım/tepki: {_clean(item.breakout_implication)}"
        )
    lines.append("")
    return lines


def _scenario_block_v2(label: str, scenario: ScenarioV2, currency: str) -> list[str]:
    lines = [
        f"### {label}: {_clean(scenario.name)}",
        "",
        f"- **Tetikleyici koşul:** {_clean(scenario.trigger_condition)}",
        f"- **İzlenecek seviye/bölge:** {_reference_v2(scenario.key_level, currency)}",
        f"- **Beklenen teknik davranış:** {_clean(scenario.expected_technical_behavior)}",
        "- **Destekleyen göstergeler:**",
    ]
    for factor in scenario.supporting_factors:
        lines.append(f"  - {_clean(factor)}")
    lines.extend(
        [
            f"- **Geçersizlik koşulu:** {_clean(scenario.invalidation_condition)}",
            f"- **Güvenilirlik:** {RELIABILITY_LABELS[scenario.reliability]}",
            "",
        ]
    )
    return lines


def _reference_v2(reference: PriceReferenceV2, currency: str) -> str:
    kind = KIND_LABELS.get(reference.kind, reference.kind)
    unit = "" if reference.kind == "indicator" else f" {currency}"
    return (
        f"{TIMEFRAME_LABELS[reference.timeframe]} · {kind} · {_clean(reference.label)} "
        f"({_format_number(reference.level)}{unit})"
    )


def _data_quality_block(dq: DataQualityReport, limitations: str | None) -> list[str]:
    timeframes = ", ".join(dq.timeframes_used) or "1d"
    lines = [
        f"- **Son tamamlanmış veri tarihi:** {_date(dq.last_completed_bar_date)}",
        f"- **Rapor üretim tarihi:** {_date(dq.report_generated_date)}",
        f"- **Kullanılan zaman dilimleri:** {timeframes}",
        f"- **Veri kaynağı:** {_clean(dq.data_source or '—')}",
        f"- **Günlük (1d) son bar:** {_date_or_dash(dq.daily_last_bar_date)} "
        f"(veri yaşı: {_age_text(dq.daily_data_age_days)}, yeterlilik: "
        f"{_sufficiency_text(dq.daily_data_sufficiency)}, bar sayısı: {dq.daily_bar_count})",
        f"- **Haftalık (1wk) son bar:** {_date_or_dash(dq.weekly_last_bar_date)} "
        f"(veri yaşı: {_age_text(dq.weekly_data_age_days)}, yeterlilik: "
        f"{_sufficiency_text(dq.weekly_data_sufficiency)}, bar sayısı: "
        f"{dq.weekly_bar_count if dq.weekly_bar_count is not None else '—'})",
        f"- **Uzun vadeli haftalık geçmiş yeterli mi:** "
        f"{'Evet' if dq.weekly_history_sufficient_for_long_term else 'Hayır'}",
        "- **Tamamlanmamış bar dışlandı mı:** "
        + (
            f"Evet — toplam {dq.incomplete_bars_excluded} "
            f"(1d: {dq.excluded_daily_incomplete_bars}, "
            f"1wk: {dq.excluded_weekly_incomplete_bars})"
            if dq.incomplete_bars_excluded > 0
            else "Hayır"
        ),
        f"- **Veri gecikmesi (stale):** {'Evet' if dq.stale else 'Hayır'} "
        f"(1d: {'Evet' if dq.daily_stale else 'Hayır'}, "
        f"1wk: {'Evet' if dq.weekly_stale else 'Hayır'})",
    ]
    if dq.data_gap_note:
        lines.append(f"- **Veri boşluğu açıklaması:** {_clean(dq.data_gap_note)}")
    if dq.warnings:
        lines.append("- **Veri uyarıları:**")
        for warning in dq.warnings:
            lines.append(f"  - {_warning_label(warning)}")
    if dq.notes:
        lines.append("- **Veri kalitesi notları:**")
        for note in dq.notes:
            lines.append(f"  - {_clean(note)}")
    if dq.model_note:
        lines.append(f"- **Değerlendirme notu:** {_clean(dq.model_note)}")
    if limitations:
        lines.extend(["", f"**Veri sınırlamaları:** {_clean(limitations)}"])
    lines.append("")
    return lines


def _age_text(value: int | None) -> str:
    return "—" if value is None else f"{value} gün"


def _sufficiency_text(value: str | None) -> str:
    if value is None:
        return "—"
    return SUFFICIENCY_LABELS.get(value, value)


def _warning_label(warning: str) -> str:
    if warning in WARNING_LABELS:
        return WARNING_LABELS[warning]
    if warning.startswith("1d:") or warning.startswith("1wk:"):
        timeframe, _, code = warning.partition(":")
        label = WARNING_LABELS.get(code)
        if label:
            return f"{timeframe}: {label}"
        return f"{timeframe}: {_clean(code)}"
    return _clean(warning)


# --- legacy v1 renderer (archive compatibility) ---------------------------


def _render_legacy(
    content: LegacyAIReportContent,
    snapshot: TechnicalAnalysisSnapshot,
    *,
    model_name: str,
    provider_name: str,
    prompt_version: str,
) -> str:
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
        lines.extend(_legacy_scenario_block(scenario))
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


def _legacy_scenario_block(scenario: LegacyScenario) -> list[str]:
    lines = [
        f"### {_clean(scenario.name)}",
        f"- **Koşul:** {_clean(scenario.condition)}",
        f"- **Beklenen davranış:** {_clean(scenario.expected_behavior)}",
    ]
    if scenario.invalidation:
        lines.append(f"- **Geçersizlik:** {_clean(scenario.invalidation)}")
    lines.append("")
    return lines


# --- shared formatting helpers -------------------------------------------


def _clean(value: str) -> str:
    """Escape HTML control characters in untrusted model text."""
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").strip()


def _format_number(value: float) -> str:
    formatted = f"{value:,.2f}"
    return formatted.replace(",", "X").replace(".", ",").replace("X", ".")


def _format_signed_pct(value: float) -> str:
    formatted = f"{value:+.2f}"
    formatted = formatted.replace(".", ",")
    return f"%{formatted}"


def _money(value: float | None, currency: str) -> str:
    if value is None:
        return "—"
    return f"{_format_number(value)} {currency}"


def _date(value) -> str:
    return value.strftime("%d.%m.%Y")


def _date_or_dash(value) -> str:
    return "—" if value is None else _date(value)
