"""Deterministic mock provider used by tests and local smoke runs.

The mock reads the request payload and returns a schema-valid Turkish draft,
so service, API, and frontend tests never call a real provider.
"""

from __future__ import annotations

import asyncio
from typing import Any

from app.ai.providers.base import LLMRequest, LLMResult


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

    async def generate(self, request: LLMRequest) -> LLMResult:
        """Return a canned report or raise the configured failure."""
        self.calls += 1
        if self._gate is not None:
            await self._gate.wait()
        if self._failure is not None:
            raise self._failure
        content = self._content_override or build_mock_report(request.payload)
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
    symbol = payload["instrument"]["symbol"]
    supports = payload["support_resistance"]["supports"]
    resistances = payload["support_resistance"]["resistances"]
    sufficiency = payload["data_quality"]["sufficiency"]

    key_supports = [
        {
            "level": zone["level"],
            "kind": "support",
            "label": "Yakın destek bölgesi",
        }
        for zone in supports[:1]
    ]
    key_resistances = [
        {
            "level": zone["level"],
            "kind": "resistance",
            "label": "Yakın direnç bölgesi",
        }
        for zone in resistances[:1]
    ]

    limitations = None
    if sufficiency != "sufficient":
        limitations = (
            "Veri seti kısmi olduğu için uzun vadeli göstergeler ve bölgeler sınırlı "
            "güvenilirliktedir; yorumlar bu kısıt altında okunmalıdır."
        )

    return {
        "as_of_bar_date": payload["as_of_bar_date"],
        "headline": f"{symbol} için doğrulanmış veriyle teknik görünüm",
        "overall_view": (
            "Fiyat hareketi, kısa ve orta vadeli ortalamalar ile destek ve direnç "
            "bölgeleri birlikte değerlendirildiğinde karışık ancak izlenebilir bir "
            "tablo sunuyor. Yorum yalnızca rapordaki doğrulanmış verilere dayanır."
        ),
        "trend": {
            "direction": "sideways",
            "summary": (
                "Kısa vadeli ortalamalar ile uzun vadeli ortalama arasındaki ilişki "
                "belirgin bir yön teyidi üretmiyor; trend yatay eğilimli görünüyor."
            ),
            "evidence": [
                {
                    "title": "Ortalama yapısı",
                    "detail": (
                        "SMA 20 ve SMA 50 seviyeleri fiyatla yakın seyrederken SMA 200 "
                        "daha uzun vadeli eğilimi temsil ediyor; kesin bir yön teyidi yok."
                    ),
                }
            ],
        },
        "momentum": {
            "direction": "mixed",
            "summary": (
                "Momentum göstergeleri aynı yönde sinyal üretmiyor; RSI 14 ve MACD "
                "birlikte değerlendirildiğinde zayıf bir tablo öne çıkıyor."
            ),
            "evidence": [
                {
                    "title": "Gösterge uyumsuzluğu",
                    "detail": (
                        "RSI 14 aşırı bölgede değil; MACD tarafında ise belirgin bir "
                        "hızlanma görülmüyor."
                    ),
                }
            ],
        },
        "volatility": {
            "regime": "normal",
            "summary": (
                "ATR 14 ve Bollinger bantları, olağan dışı bir volatilite genişlemesine "
                "işaret etmiyor; bant içi hareket baskın görünüyor."
            ),
            "evidence": [
                {
                    "title": "Bant genişliği",
                    "detail": (
                        "Bollinger bantları aşırı açılmadığı için volatilite normal aralıkta "
                        "kabul edilebilir."
                    ),
                }
            ],
        },
        "support_resistance": {
            "summary": (
                "Fiyat, doğrulanmış destek ve direnç bölgeleri arasında işlem görüyor; "
                "bölgelerin temas sayıları güvenilirlik açısından ayırt edici."
            ),
            "key_supports": key_supports,
            "key_resistances": key_resistances,
        },
        "positive_signals": [
            {
                "title": "Destek korunumu",
                "detail": (
                    "Fiyatın destek bölgesi üzerinde kalması kısa vadeli görünümü "
                    "destekleyen bir unsur olarak öne çıkıyor."
                ),
            }
        ],
        "risks": [
            {
                "title": "Yön teyidi eksikliği",
                "detail": (
                    "Trend ve momentum göstergelerinin aynı yönü işaret etmemesi, "
                    "ani yön değişimlerine karşı temkinli olunmasını gerektiriyor."
                ),
            }
        ],
        "conflicting_signals": [
            {
                "title": "Ortalama ve momentum ayrışması",
                "detail": (
                    "Ortalama yapısı yatay eğilim gösterirken momentum göstergeleri "
                    "karışık sinyal üretiyor."
                ),
            }
        ],
        "scenarios": [
            {
                "name": "Direnç üzerinde kalıcılık",
                "condition": "Fiyat, direnç bölgesinin üzerinde günlük kapanış yaparsa",
                "expected_behavior": (
                    "Yukarı yönlü eğilimin güçlenmesi ve direnç bölgesinin destek "
                    "olarak yeniden test edilmesi beklenebilir."
                ),
                "invalidation": "Fiyatın direnç bölgesinin altına geri dönmesi.",
            },
            {
                "name": "Destek altına sarkma",
                "condition": "Fiyat, destek bölgesinin altında günlük kapanış yaparsa",
                "expected_behavior": (
                    "Aşağı yönlü riskin artması ve bir sonraki destek bölgesinin "
                    "gündeme gelmesi beklenebilir."
                ),
                "invalidation": "Fiyatın destek bölgesinin üzerine yeniden çıkması.",
            },
        ],
        "conclusion": (
            "Doğrulanmış göstergeler belirgin bir yön teyidi üretmiyor. Destek ve direnç "
            "bölgeleriyle birlikte izlenmesi, veri sınırlamalarının dikkate alınması "
            "gerekiyor. Bu değerlendirme yatırım tavsiyesi değildir."
        ),
        "data_limitations": limitations,
    }
