"""Deterministic mock provider used by tests and local smoke runs.

The mock reads the M4.1 request payload (daily + optional weekly verified
snapshot) and returns a schema-valid Turkish draft.  It never invents a price,
indicator value, date, percentage, or volume, so service/API tests can exercise
the full validation pipeline without calling a real provider.
"""

from __future__ import annotations

import asyncio
from typing import Any

from app.ai.portfolio_review_schema import PortfolioReviewDraft
from app.ai.providers.base import LLMRequest, LLMResult

INDICATOR_PATHS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("sma_20", ("indicators", "sma_20")),
    ("sma_50", ("indicators", "sma_50")),
    ("sma_200", ("indicators", "sma_200")),
    ("ema_12", ("indicators", "ema_12")),
    ("ema_26", ("indicators", "ema_26")),
    ("rsi_14", ("indicators", "rsi_14")),
    ("macd_line", ("indicators", "macd", "line")),
    ("macd_signal", ("indicators", "macd", "signal")),
    ("macd_histogram", ("indicators", "macd", "histogram")),
    ("bollinger_basis", ("indicators", "bollinger_bands", "basis")),
    ("bollinger_upper", ("indicators", "bollinger_bands", "upper")),
    ("bollinger_lower", ("indicators", "bollinger_bands", "lower")),
    ("atr_14", ("indicators", "atr_14")),
)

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

TIMEFRAME_LABELS = {"1d": "Günlük", "1wk": "Haftalık"}
HORIZON_LABELS = {
    "short_term": "kısa vadeli",
    "medium_term": "orta vadeli",
    "long_term": "uzun vadeli",
}
OUTLOOK_LABELS = {
    "positive": "Pozitif",
    "neutral": "Nötr",
    "negative": "Negatif",
    "insufficient_data": "Veri yetersiz",
}


class MockLLMProvider:
    """A configurable, network-free LLM provider."""

    name = "mock"

    def __init__(
        self,
        model_name: str = "mock-model",
        *,
        content_override: dict[str, Any] | None = None,
        failure: Exception | None = None,
        gate: asyncio.Event | None = None,
    ) -> None:
        self.model_name = model_name
        self._content_override = content_override
        self._failure = failure
        self._gate = gate
        self.calls = 0
        self.requests: list[LLMRequest] = []

    async def generate(self, request: LLMRequest) -> LLMResult:
        """Return a canned report or raise the configured failure."""
        self.calls += 1
        self.requests.append(request)
        if self._gate is not None:
            await self._gate.wait()
        if self._failure is not None:
            raise self._failure
        if self._content_override is not None:
            content = self._content_override
        elif request.response_schema is PortfolioReviewDraft:
            content = build_mock_portfolio_review(request.payload)
        else:
            content = build_mock_report(request.payload)
        return LLMResult(
            content=dict(content),
            model_name=self.model_name,
            finish_reason="STOP",
            input_tokens=len(str(request.payload)) // 4,
            output_tokens=len(str(content)) // 4,
            latency_ms=1,
        )


def build_mock_report(payload: dict[str, Any]) -> dict[str, Any]:
    """Build a report that satisfies schema and snapshot validation."""
    metadata = payload["instrument_metadata"]
    symbol = metadata["symbol"]
    daily = payload["daily_analysis"]
    weekly = payload.get("weekly_analysis")
    readiness = payload["analysis_context"]["horizon_readiness"]
    freshness = payload["data_freshness"]

    daily_signal = _trend_signal(daily)
    weekly_signal = _trend_signal(weekly) if weekly is not None else "unclear"

    short_outlook = _horizon_outlook(readiness["short_term"], daily_signal)
    medium_outlook = _horizon_outlook(readiness["medium_term"], weekly_signal)
    long_outlook = _horizon_outlook(readiness["long_term"], weekly_signal)
    overall = _overall_outlook(
        [
            (readiness["short_term"]["sufficient"], short_outlook),
            (readiness["medium_term"]["sufficient"], medium_outlook),
            (readiness["long_term"]["sufficient"], long_outlook),
        ]
    )

    indicators = _indicator_interpretations(daily, weekly)
    supports = _support_resistance_levels(daily, weekly, "supports")
    resistances = _support_resistance_levels(daily, weekly, "resistances")
    references = _scenario_references(daily, weekly)

    short_texts = _horizon_texts(
        "short_term",
        readiness["short_term"],
        short_outlook,
        daily,
        counterpart=None,
    )
    medium_texts = _horizon_texts(
        "medium_term",
        readiness["medium_term"],
        medium_outlook,
        weekly,
        counterpart=daily_signal,
        weekly_signal=weekly_signal,
    )
    long_texts = _horizon_texts(
        "long_term",
        readiness["long_term"],
        long_outlook,
        weekly,
        counterpart=None,
    )

    scenarios = _scenarios(
        overall=overall,
        references=references,
        daily=daily,
        weekly=weekly,
        short_ready=bool(readiness["short_term"]["sufficient"]),
        medium_ready=bool(readiness["medium_term"]["sufficient"]),
        long_ready=bool(readiness["long_term"]["sufficient"]),
    )
    watchlist = _watchlist(references)
    limitations = _limitations(payload)
    data_quality = (
        "Veri kalitesi değerlendirmesi backend tarafından hesaplanan tarih, tazelik ve "
        "zaman dilimi bilgileriyle uyumludur; ayrıntılar veri kalitesi bölümünde yer alır."
    )

    return {
        "as_of_bar_date": payload["as_of_bar_date"],
        "headline": f"{symbol} için çok vadeli teknik görünüm",
        "executive_summary": _executive_summary(
            symbol=symbol,
            overall=overall,
            short_outlook=short_outlook,
            medium_outlook=medium_outlook,
            long_outlook=long_outlook,
            weekly_available=weekly is not None,
            stale=bool(freshness.get("stale")),
        ),
        "overall_technical_outlook": overall,
        "time_horizon_analysis": {
            "short_term": short_texts,
            "medium_term": medium_texts,
            "long_term": long_texts,
        },
        "indicator_interpretation": indicators,
        "support_resistance_analysis": {
            "summary": (
                "Fiyat, doğrulanmış destek ve direnç bölgeleri arasında hareket ediyor; "
                "uzaklık yüzdeleri backend tarafından hesaplanmıştır."
            ),
            "supports": supports,
            "resistances": resistances,
        },
        "scenarios": scenarios,
        "watchlist": watchlist,
        "data_quality": data_quality,
        "limitations": limitations,
    }


def _get_path(data: Any, path: tuple[str, ...]) -> Any:
    current = data
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _trend_signal(snapshot: dict[str, Any] | None) -> str:
    if snapshot is None:
        return "unclear"
    derived = snapshot.get("derived_metrics") or {}
    keys = (
        "price_above_sma_20",
        "price_above_sma_50",
        "price_above_sma_200",
        "price_above_ema_50",
        "ema_12_above_ema_26",
        "macd_line_above_signal",
        "macd_histogram_positive",
    )
    positive = 0
    negative = 0
    for key in keys:
        value = derived.get(key)
        if value is True:
            positive += 1
        elif value is False:
            negative += 1
    if positive == 0 and negative == 0:
        return "unclear"
    net = positive - negative
    if net >= 2:
        return "positive"
    if net <= -2:
        return "negative"
    return "neutral"


def _horizon_outlook(readiness: dict[str, Any], signal: str) -> str:
    if not readiness.get("sufficient"):
        return "insufficient_data"
    if signal == "positive":
        return "positive"
    if signal == "negative":
        return "negative"
    return "neutral"


def _overall_outlook(values: list[tuple[bool, str]]) -> str:
    sufficient = [outlook for enough, outlook in values if enough]
    if not sufficient:
        return "insufficient_data"
    positive = sufficient.count("positive")
    negative = sufficient.count("negative")
    if positive > negative and positive > 0:
        return "positive"
    if negative > positive and negative > 0:
        return "negative"
    return "neutral"


def _horizon_texts(
    horizon: str,
    readiness: dict[str, Any],
    outlook: str,
    snapshot: dict[str, Any] | None,
    *,
    counterpart: str | None = None,
    weekly_signal: str | None = None,
) -> dict[str, str]:
    label = HORIZON_LABELS[horizon]
    if not readiness.get("sufficient"):
        if horizon == "long_term":
            what_we_see = (
                "Uzun vadeli teknik görünüm için yeterli tarihsel veri bulunmuyor. "
                "Haftalık veri seti uzun vadeli yapıyı değerlendirmek için yeterli değil."
            )
        elif horizon == "medium_term":
            what_we_see = (
                "Orta vadeli teknik görünüm için yeterli haftalık veri bulunmuyor; "
                "haftalık göstergeler güvenilir bir yön okuması için henüz hazır değil."
            )
        else:
            what_we_see = (
                "Kısa vadeli teknik görünüm için gerekli göstergelerin tamamı henüz "
                "doğrulanmış günlük veriyle hesaplanamıyor."
            )
        return {
            "outlook": "insufficient_data",
            "what_we_see": what_we_see,
            "investor_meaning": (
                f"Bu nedenle {label} yön ve alıcı-satıcı dengesi için güvenilir bir teknik "
                "yorum yapılamıyor; eksik veri tamamlanmadan kesin bir sonuç çıkarılmamalı."
            ),
            "what_could_change": (
                f"Daha uzun ve güncel doğrulanmış bar geçmişi oluştuğunda {label} "
                "değerlendirme yeniden hesaplanabilir ve görünüm güncellenebilir."
            ),
        }

    if horizon == "short_term":
        if outlook == "positive":
            what_we_see = (
                "Günlük fiyat yapısı kısa vadeli ortalamaların üzerinde ve momentum "
                "göstergeleri aynı yönde olumlu bir tablo çiziyor."
            )
            meaning = (
                "Kısa vadede alıcıların kontrolü elinde tuttuğu bir yapı görülüyor; yine de "
                "teknik göstergeler koşullu okunmalı ve destek bölgeleri izlenmelidir."
            )
        elif outlook == "negative":
            what_we_see = (
                "Günlük fiyat yapısı kısa vadeli ortalamaların altında ve momentum "
                "göstergeleri zayıf bir görünüme işaret ediyor."
            )
            meaning = (
                "Kısa vadede satıcı baskısının öne çıktığı bir yapı var; tepki yükselişleri "
                "ancak direnç bölgeleri aşıldıkça anlam kazanabilir."
            )
        else:
            what_we_see = (
                "Günlük fiyat yapısı kısa vadeli ortalamalarla karışık bir tablo çiziyor; "
                "belirgin bir yön teyidi henüz oluşmuş değil."
            )
            meaning = (
                "Kısa vadede alıcı ve satıcı dengesi belirsiz görünüyor; yön arayışının "
                "sürmesi nedeniyle destek ve direnç bölgeleri öne çıkıyor."
            )
        what_could_change = (
            "Fiyatın önemli destek veya direnç bölgesi çevresinde kalıcı kapanış yapması "
            "kısa vadeli görünümü değiştirebilir."
        )
    elif horizon == "medium_term":
        if counterpart == "negative" and weekly_signal == "positive":
            what_we_see = (
                "Haftalık ana trend olumlu görünürken günlük tarafta zayıflık var; bu tablo "
                "ana trend içinde normal bir düzeltme olarak değerlendirilebilir ancak "
                "trend bozulması olup olmadığı haftalık desteklerin korunmasına bağlıdır."
            )
        elif counterpart == "positive" and weekly_signal == "negative":
            what_we_see = (
                "Haftalık ana trend zayıf görünürken günlük tarafta toparlanma var; bu "
                "hareket ana trend içinde tepki olarak kalabilir, kalıcı trend değişimi "
                "için haftalık göstergelerin güçlenmesi gerekir."
            )
        elif weekly_signal == "positive" and counterpart == "positive":
            what_we_see = (
                "Haftalık ve günlük yapı aynı yönde olumlu; belirgin bir kısa vadeli "
                "zayıflık görülmediği için trend bozulması sinyali yok, sınırlı geri "
                "çekilmeler normal düzeltme kapsamında izlenebilir."
            )
        elif weekly_signal == "negative" and counterpart == "negative":
            what_we_see = (
                "Haftalık ve günlük yapı aynı yönde zayıf; kısa vadeli zayıflık ana "
                "trendde bozulmaya işaret ediyor ve toparlanma için daha fazla teyit gerekiyor."
            )
        elif weekly_signal == "positive":
            what_we_see = (
                "Haftalık ana trend olumlu, günlük yapı ise karışık; kısa vadeli zayıflık "
                "tek başına trend bozulması sayılmamalı, normal bir düzeltme olup olmadığı "
                "haftalık desteklerin korunmasıyla netleşir."
            )
        elif weekly_signal == "negative":
            what_we_see = (
                "Haftalık ana trend zayıf, günlük yapı ise karışık; kısa vadeli hareket "
                "trend bozulmasından çok tepki niteliğinde olabilir, kalıcı dönüş için "
                "haftalık göstergelerde teyit gerekir."
            )
        else:
            what_we_see = (
                "Haftalık ana trend belirgin bir yön üretmiyor; kısa vadeli zayıflık tek "
                "başına trend bozulması olarak okunmamalı, ancak normal düzeltme olduğunu "
                "doğrulamak için haftalık desteğin korunması gerekir."
            )
        if outlook == "positive":
            meaning = (
                "Orta vadeli ana yapı olumlu olduğu için kısa vadeli dalgalanmalar daha çok "
                "normal düzeltme olarak okunabilir; yine de haftalık desteklerin korunması "
                "trendin sürekliliği açısından belirleyicidir."
            )
        elif outlook == "negative":
            meaning = (
                "Orta vadeli ana yapı zayıf olduğu için kısa vadeli toparlanmalar tek başına "
                "trend değişimi anlamına gelmez; haftalık dirençler aşılmadıkça temkinli "
                "bir teknik okuma gerekir."
            )
        else:
            meaning = (
                "Orta vadede yön belirsiz olduğu için kısa vadeli zayıflığın ana trend "
                "içinde normal bir düzeltme mi yoksa bozulma mı olduğu ancak haftalık "
                "destek ve dirençlerin kırılımıyla netleşebilir."
            )
        what_could_change = (
            "Haftalık kapanışların önemli destek veya direnç bölgesinin ötesine geçmesi "
            "orta vadeli görünümü yeniden şekillendirebilir."
        )
    else:
        if outlook == "positive":
            what_we_see = (
                "Haftalık fiyat yapısı uzun vadeli ortalamaların üzerinde ve ana trend "
                "göstergeleri olumlu yönde uyumlu görünüyor."
            )
            meaning = (
                "Uzun vadeli teknik yapı olumlu bir eğilim sunuyor; bu yalnızca fiyat "
                "davranışına ilişkin teknik bir değerlendirmedir, şirket veya fon getirisi "
                "tahmini değildir."
            )
        elif outlook == "negative":
            what_we_see = (
                "Haftalık fiyat yapısı uzun vadeli ortalamanın altında ve ana trend "
                "göstergeleri zayıf bir görünümü destekliyor."
            )
            meaning = (
                "Uzun vadeli teknik yapı zayıf bir eğilim sunuyor; bu yalnızca fiyat "
                "davranışına ilişkin teknik bir değerlendirmedir, şirket veya fon getirisi "
                "tahmini değildir."
            )
        else:
            what_we_see = (
                "Haftalık fiyat yapısı uzun vadeli ortalama çevresinde karışık bir görünüm "
                "çiziyor; ana trend yönü için net bir teyit bulunmuyor."
            )
            meaning = (
                "Uzun vadeli teknik yapı belirgin bir yön sunmuyor; bu yalnızca fiyat "
                "davranışına ilişkin teknik bir değerlendirmedir, şirket veya fon getirisi "
                "tahmini değildir."
            )
        what_could_change = (
            "Haftalık kapanışların uzun vadeli ortalamalar ve önemli destek veya direnç "
            "bölgeleri çevresinde kalıcılık kazanması uzun vadeli görünümü değiştirebilir."
        )

    return {
        "outlook": outlook,
        "what_we_see": what_we_see,
        "investor_meaning": meaning,
        "what_could_change": what_could_change,
    }


def _indicator_interpretations(
    daily: dict[str, Any],
    weekly: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    selection = (
        ("sma_20", "sma_50", "rsi_14", "macd_line", "ema_12"),
        ("sma_50", "rsi_14", "macd_line", "sma_200"),
    )
    snapshots: list[tuple[str, dict[str, Any], tuple[str, ...]]] = [("1d", daily, selection[0])]
    if weekly is not None:
        snapshots.append(("1wk", weekly, selection[1]))
    for timeframe, snapshot, keys in snapshots:
        for key in keys:
            path = next(path for name, path in INDICATOR_PATHS if name == key)
            value = _get_path(snapshot, path)
            if value is None:
                continue
            items.append(_indicator_item(timeframe, snapshot, key, float(value)))
            if len(items) >= 6:
                return items
    return items


def _indicator_item(
    timeframe: str,
    snapshot: dict[str, Any],
    key: str,
    value: float,
) -> dict[str, Any]:
    label = INDICATOR_LABELS[key]
    timeframe_label = TIMEFRAME_LABELS[timeframe]
    horizon = "kısa vadeli" if timeframe == "1d" else "orta ve uzun vadeli"
    close = snapshot.get("last_close")
    derived = snapshot.get("derived_metrics") or {}
    if key == "rsi_14":
        zone = derived.get("rsi_zone_label") or "Nötr"
        state = f"{zone} bölge"
    elif key in ("sma_20", "sma_50", "sma_200", "ema_12", "ema_26"):
        if close is None:
            state = "Orta seviye"
        else:
            state = "Fiyatın üzerinde" if close > value else "Fiyatın altında"
    elif key.startswith("macd"):
        state = "Pozitif bölge" if value > 0 else "Negatif bölge"
    elif key.startswith("bollinger"):
        state = "Bant seviyesi"
    else:
        state = "Volatilite ölçüsü"
    return {
        "timeframe": timeframe,
        "indicator": key,
        "value": value,
        "state": state,
        "meaning": (
            f"{timeframe_label} {label} değeri, {horizon} teknik yönelimin ve "
            "alıcı-satıcı dengesinin değerlendirilmesine katkı sağlar."
        ),
        "consistency": (
            "Diğer göstergelerle birlikte okunduğunda tek başına net bir yön teyidi üretmez."
        ),
    }


def _support_resistance_levels(
    daily: dict[str, Any],
    weekly: dict[str, Any] | None,
    side: str,
) -> list[dict[str, Any]]:
    kind = "support" if side == "supports" else "resistance"
    result: list[dict[str, Any]] = []
    sources: list[tuple[str, dict[str, Any]]] = [("1d", daily)]
    if weekly is not None:
        sources.append(("1wk", weekly))
    for timeframe, snapshot in sources:
        zones = (snapshot.get("support_resistance") or {}).get(side) or []
        for zone in zones[:1]:
            result.append(
                {
                    "timeframe": timeframe,
                    "level": zone["level"],
                    "kind": kind,
                    "label": (
                        f"{TIMEFRAME_LABELS[timeframe]} "
                        f"{'destek' if kind == 'support' else 'direnç'} bölgesi"
                    ),
                    "significance": (
                        "Bölge, fiyatın daha önce tepki verdiği doğrulanmış bir seviye "
                        "olarak teknik karar noktası işlevi görür."
                    ),
                    "breakout_implication": (
                        "Bu bölgenin ötesinde kalıcı kapanış oluşması kısa vadeli teknik "
                        "dengenin yeniden fiyatlanmasına yol açabilir."
                    ),
                }
            )
            if len(result) >= 3:
                return result
    return result


def _scenario_references(
    daily: dict[str, Any],
    weekly: dict[str, Any] | None,
) -> dict[str, dict[str, Any] | None]:
    def first_zone(side: str) -> tuple[str, dict[str, Any]] | None:
        for timeframe, snapshot in (("1d", daily), ("1wk", weekly)):
            if snapshot is None:
                continue
            zones = (snapshot.get("support_resistance") or {}).get(side) or []
            if zones:
                return timeframe, zones[0]
        return None

    support = first_zone("supports")
    resistance = first_zone("resistances")
    daily_close = daily.get("last_close")
    last_close_reference: dict[str, Any] | None = None
    if daily_close is not None:
        last_close_reference = {
            "level": daily_close,
            "kind": "last_close",
            "timeframe": "1d",
            "label": "Son tamamlanmış kapanış",
        }
    return {
        "support": (
            {
                "level": support[1]["level"],
                "kind": "support",
                "timeframe": support[0],
                "label": (f"{TIMEFRAME_LABELS[support[0]]} destek bölgesi"),
            }
            if support is not None
            else last_close_reference
        ),
        "resistance": (
            {
                "level": resistance[1]["level"],
                "kind": "resistance",
                "timeframe": resistance[0],
                "label": (f"{TIMEFRAME_LABELS[resistance[0]]} direnç bölgesi"),
            }
            if resistance is not None
            else last_close_reference
        ),
        "last_close": last_close_reference,
    }


def _scenarios(
    *,
    overall: str,
    references: dict[str, dict[str, Any] | None],
    daily: dict[str, Any],
    weekly: dict[str, Any] | None,
    short_ready: bool,
    medium_ready: bool,
    long_ready: bool,
) -> dict[str, Any]:
    support_ref = references.get("support") or references.get("last_close")
    resistance_ref = references.get("resistance") or references.get("last_close")
    last_close_ref = references.get("last_close")
    if support_ref is None or resistance_ref is None or last_close_ref is None:
        raise ValueError("snapshot has no price reference for scenarios")
    if not (short_ready and medium_ready):
        reliability = "low"
    elif not long_ready:
        reliability = "medium"
    else:
        reliability = "high"

    daily_signal = _trend_signal(daily)
    weekly_signal = _trend_signal(weekly) if weekly is not None else "unclear"
    positive_factors = _supporting_factors(daily_signal, weekly_signal, "positive")
    negative_factors = _supporting_factors(daily_signal, weekly_signal, "negative")
    neutral_factors = [
        "Fiyatın destek ve direnç bölgeleri arasında kalması",
        "Göstergelerin karışık yönlü seyretmesi",
    ]

    if overall == "positive":
        base_name = "Olumlu yapının korunması"
        base_trigger = "Fiyat, en yakın destek bölgesi üzerinde tutunmaya devam ederse"
        base_level = support_ref
        base_expected = (
            "Mevcut olumlu teknik yapı korunur ve fiyat destek bölgesi üzerinde "
            "kalıcılık sağladıkça alıcı kontrolü sürebilir."
        )
        base_factors = positive_factors
    elif overall == "negative":
        base_name = "Zayıf yapının sürmesi"
        base_trigger = "Fiyat, en yakın direnç bölgesini aşamadıkça mevcut zayıf yapı korunursa"
        base_level = resistance_ref
        base_expected = (
            "Zayıf teknik görünüm sürer ve fiyat direnç bölgesi altında kaldıkça "
            "satıcı baskısı öne çıkmaya devam edebilir."
        )
        base_factors = negative_factors
    else:
        base_name = "Yatay dengenin sürmesi"
        base_trigger = "Fiyat, destek ve direnç bölgeleri arasında kaldıkça"
        base_level = support_ref if support_ref.get("kind") == "support" else last_close_ref
        base_expected = (
            "Fiyat, doğrulanmış destek ve direnç bölgeleri arasındaki bantta hareket "
            "etmeye devam eder ve yön için ek teyit oluşmaz."
        )
        base_factors = neutral_factors

    return {
        "bullish": {
            "name": "Olumlu teknik kırılım",
            "trigger_condition": (
                "Fiyat, belirtilen direnç bölgesinin üzerinde kalıcı kapanış yaparsa"
            ),
            "key_level": resistance_ref,
            "expected_technical_behavior": (
                "Direnç bölgesi destek olarak yeniden test edilebilir ve yukarı yönlü "
                "teknik eğilim güç kazanabilir."
            ),
            "supporting_factors": positive_factors,
            "invalidation_condition": ("Fiyatın direnç bölgesinin altına geri dönmesi"),
            "reliability": reliability,
        },
        "base": {
            "name": base_name,
            "trigger_condition": base_trigger,
            "key_level": base_level,
            "expected_technical_behavior": base_expected,
            "supporting_factors": base_factors,
            "invalidation_condition": (
                "Fiyatın ana destek veya direnç bölgesinin ötesinde kalıcı kapanış yapması"
            ),
            "reliability": reliability,
        },
        "bearish": {
            "name": "Olumsuz teknik zayıflama",
            "trigger_condition": (
                "Fiyat, belirtilen destek bölgesinin altında kalıcı kapanış yaparsa"
            ),
            "key_level": support_ref,
            "expected_technical_behavior": (
                "Aşağı yönlü baskı artabilir ve fiyat bir sonraki destek bölgesini test edebilir."
            ),
            "supporting_factors": negative_factors,
            "invalidation_condition": ("Fiyatın destek bölgesinin üzerine yeniden dönmesi"),
            "reliability": reliability,
        },
    }


def _supporting_factors(
    daily_signal: str,
    weekly_signal: str,
    direction: str,
) -> list[str]:
    if direction == "positive":
        factors: list[str] = []
        if daily_signal in ("positive", "neutral"):
            factors.append("Günlük fiyat yapısının kısa vadeli ortalamalar üzerinde kalması")
        if weekly_signal in ("positive", "neutral"):
            factors.append("Haftalık yapının ana trendde belirgin bozulma göstermemesi")
        if not factors:
            factors.append("Direnç bölgesi üzerinde kalıcı kapanış oluşması")
        return factors[:4]
    factors = []
    if daily_signal in ("negative", "neutral"):
        factors.append("Günlük fiyat yapısının kısa vadeli ortalamalar altında kalması")
    if weekly_signal in ("negative", "neutral"):
        factors.append("Haftalık yapıda ana trendin zayıf seyretmesi")
    if not factors:
        factors.append("Destek bölgesi altında kalıcı kapanış oluşması")
    return factors[:4]


def _watchlist(references: dict[str, dict[str, Any] | None]) -> list[dict[str, Any]]:
    return [
        {
            "title": "Destek bölgesi takibi",
            "detail": (
                "Fiyatın en yakın destek bölgesi çevresindeki kapanışları mevcut teknik "
                "yapının korunup korunmadığını gösterir."
            ),
            "reference": references.get("support"),
        },
        {
            "title": "Direnç bölgesi takibi",
            "detail": (
                "Direnç bölgesinin aşılıp aşılmaması yukarı yönlü teknik senaryonun "
                "güçlenip güçlenmediğini gösterecektir."
            ),
            "reference": references.get("resistance"),
        },
        {
            "title": "Veri tazeliği ve yeni barlar",
            "detail": (
                "Yeni tamamlanmış günlük ve haftalık barlar geldikçe göstergeler ve "
                "destek-direnç bölgeleri değişebileceği için rapor güncellenmelidir."
            ),
            "reference": None,
        },
    ]


def _limitations(payload: dict[str, Any]) -> str | None:
    freshness = payload["data_freshness"]
    readiness = payload["analysis_context"]["horizon_readiness"]
    weekly = payload.get("weekly_analysis")
    daily = payload["daily_analysis"]
    required = (
        daily.get("data_sufficiency") != "sufficient"
        or weekly is None
        or weekly.get("data_sufficiency") != "sufficient"
        or bool(freshness.get("stale"))
        or int(freshness.get("incomplete_bars_excluded") or 0) > 0
        or not bool(freshness.get("weekly_history_sufficient_for_long_term"))
        or any(not item.get("sufficient") for item in readiness.values())
    )
    if not required:
        return None
    return (
        "Bu rapor yalnızca tamamlanmış ve doğrulanmış barlara dayanır; eksik, gecikmiş veya "
        "yetersiz veri bulunan vadelerde yorumlar sınırlı güvenilirliktedir ve veri kalitesi "
        "notları dikkate alınmalıdır."
    )


def _executive_summary(
    *,
    symbol: str,
    overall: str,
    short_outlook: str,
    medium_outlook: str,
    long_outlook: str,
    weekly_available: bool,
    stale: bool,
) -> str:
    if overall == "insufficient_data":
        first = (
            f"{symbol} için doğrulanmış teknik veriler sınırlı olduğu için genel görünüm "
            "veri yetersiz olarak değerlendiriliyor."
        )
    else:
        first = (
            f"{symbol} için doğrulanmış günlük ve haftalık teknik veriler birlikte "
            f"değerlendirildiğinde genel teknik görünüm {OUTLOOK_LABELS[overall].lower()} "
            "yönde bir tablo sunuyor."
        )
    second = (
        "Kısa vadeli günlük yapı "
        f"{OUTLOOK_LABELS[short_outlook].lower()}, orta vadeli haftalık yapı "
        f"{OUTLOOK_LABELS[medium_outlook].lower()} ve uzun vadeli yapı "
        f"{OUTLOOK_LABELS[long_outlook].lower()} olarak okunuyor."
    )
    if weekly_available:
        third = (
            "Kısa vadeli dalgalanmalar orta ve uzun vadeli ana trendden ayrı "
            "değerlendirildi; haftalık destek ve dirençler trendin sürekliliği açısından "
            "belirleyici."
        )
    else:
        third = (
            "Haftalık veri bulunmadığı için orta ve uzun vadeli teknik görünüm "
            "değerlendirilemiyor; yorum yalnızca günlük verilerle sınırlı."
        )
    fourth = (
        "En yakın destek ve direnç bölgeleri ile veri kalitesi uyarıları raporun "
        "devamında ayrıntılı olarak yer alıyor."
        if not stale
        else (
            "Veri gecikmesi bulunduğu için güncel piyasa hareketleri analize dahil "
            "değildir; destek ve direnç bölgeleri ile veri kalitesi uyarıları raporun "
            "devamında yer alıyor."
        )
    )
    return " ".join((first, second, third, fourth))


# --- M9.2 approved portfolio review mock ----------------------------------

_PORTFOLIO_RISK_LABELS = {"low": "düşük", "moderate": "orta", "high": "yüksek"}
_PORTFOLIO_HORIZON_LABELS = {"short": "kısa", "medium": "orta", "long": "uzun"}
_PORTFOLIO_LIQUIDITY_LABELS = {"low": "düşük", "moderate": "orta", "high": "yüksek"}
_PORTFOLIO_FREE_TEXT_FIELDS = ("thesis", "expectation", "change_reason")


def build_mock_portfolio_review(payload: dict[str, Any]) -> dict[str, Any]:
    """Build a deterministic review using only values and counts in the payload."""
    currency = str(payload.get("reporting_currency") or "TRY")
    portfolio = payload.get("portfolio") or {}
    profile = payload.get("profile")
    decisions = payload.get("decisions") or []
    options = payload.get("options") or {}
    included_optional = set(options.get("included_optional_fields") or [])
    include_absolute = bool(options.get("include_absolute_amounts"))
    position_count = int(portfolio.get("position_count") or 0)
    account_count = int(portfolio.get("account_count") or 0)
    total_open = int(payload.get("decisions_total_open") or 0)
    truncated = bool(payload.get("decisions_truncated"))

    headline = f"{currency} portföy ve yatırımcı bağlamı değerlendirmesi"
    executive_summary = (
        f"Onaylanan {currency} bağlamında {position_count} pozisyon ve {account_count} hesap "
        "özeti yer alıyor. Açık karar kayıtlarının toplam sayısı "
        f"{total_open} olarak paylaşıldı. Bu değerlendirme yalnızca onaylanan oranları, "
        "yapılandırılmış profili ve açık karar özetlerini yorumlar; yatırım tavsiyesi değildir."
    )
    portfolio_observations = (
        "Portföy dağılımı yalnızca raporlama para birimi bazındaki oranlar ve getiri yüzdesiyle "
        "sınırlı olarak değerlendirildi. Veri kalitesi bölümündeki kodlu uyarılar, eksik fiyat "
        "veya kur bilgisi bulunan kalemlerde yorumun sınırlı kalması gerektiğini gösteriyor."
    )
    if include_absolute:
        portfolio_observations += (
            " Mutlak portföy tutarları kullanıcı onayıyla bağlama dahil edilmiştir."
        )

    if profile is None:
        profile_considerations = (
            "Yatırımcı profili kayıtlı olmadığı için risk toleransı, yatırım ufku ve likidite "
            "ihtiyacı değerlendirmesi yapılamıyor; yorum yalnızca portföy dağılımı ve karar "
            "bağlamıyla sınırlıdır."
        )
    else:
        risk = _PORTFOLIO_RISK_LABELS.get(
            str(profile.get("risk_tolerance")), str(profile.get("risk_tolerance"))
        )
        horizon = _PORTFOLIO_HORIZON_LABELS.get(
            str(profile.get("investment_horizon")), str(profile.get("investment_horizon"))
        )
        liquidity = _PORTFOLIO_LIQUIDITY_LABELS.get(
            str(profile.get("liquidity_need")), str(profile.get("liquidity_need"))
        )
        profile_considerations = (
            f"Kayıtlı profilde risk toleransı {risk}, yatırım ufku {horizon} ve likidite "
            f"ihtiyacı {liquidity} düzeyinde tanımlı. Değerlendirme bu yapılandırılmış alanlarla "
            "sınırlı tutuldu ve profilde yer almayan kişisel bilgiler kullanılmadı."
        )
        if {"objectives", "constraints"} & included_optional:
            profile_considerations += (
                " Seçilen profil serbest metinleri kullanıcı onayıyla bağlama dahil edilmiştir."
            )

    if not decisions:
        decision_context = (
            "Açık karar kaydı bulunmuyor; bu nedenle karar gerekçeleri ve değişiklik nedenleri "
            "değerlendirmeye dahil edilmedi."
        )
    else:
        decision_context = (
            "Bağlamdaki açık karar özetleri hedef türü, hedef etiketi ve gözden geçirme tarihiyle "
            f"sınırlı olarak yorumlandı; toplam açık karar sayısı {total_open}."
        )
        if truncated:
            decision_context += (
                " Deterministik kayıt sınırı nedeniyle açık kararların tamamı bağlama dahil "
                "edilmedi."
            )
        if set(_PORTFOLIO_FREE_TEXT_FIELDS) & included_optional:
            decision_context += (
                " Seçilen karar metinleri kullanıcı onayıyla bağlama dahil edilmiştir."
            )

    information_gaps: list[str] = []
    if profile is None:
        information_gaps.append("Yatırımcı profili kayıtlı değil.")
    if not include_absolute:
        information_gaps.append("Mutlak portföy tutarları bağlama dahil edilmedi.")
    if not decisions:
        information_gaps.append("Açık karar kaydı bulunmuyor.")
    elif truncated:
        information_gaps.append("Açık kararların bir kısmı kayıt sınırıyla kırpıldı.")
    if decisions and not (set(_PORTFOLIO_FREE_TEXT_FIELDS) & included_optional):
        information_gaps.append("Karar gerekçe ve beklenti metinleri bağlama dahil edilmedi.")
    if not information_gaps:
        information_gaps.append(
            "Piyasa verisi tazeliği yalnızca kodlu uyarı özetleriyle sınırlıdır."
        )

    return {
        "headline": headline,
        "executive_summary": executive_summary,
        "portfolio_observations": portfolio_observations,
        "profile_considerations": profile_considerations,
        "decision_context": decision_context,
        "information_gaps": information_gaps[:5],
        "limitations": (
            "Bu değerlendirme yalnızca kullanıcının onayladığı minimize edilmiş bağlamla "
            "sınırlıdır; yatırım tavsiyesi veya kesin sonuç vaadi içermez."
        ),
    }
