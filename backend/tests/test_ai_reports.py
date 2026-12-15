"""Unit tests for M4 AI report contracts, prompt, validation, and providers."""

import asyncio
import json
import logging
from datetime import date, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from google.genai import errors as genai_errors
from pydantic import ValidationError

from app.ai.errors import (
    LLMAuthError,
    LLMConfigurationError,
    LLMInvalidOutputError,
    LLMRateLimitError,
    LLMTimeoutError,
)
from app.ai.markdown import DISCLAIMER, render_report_markdown
from app.ai.prompt import build_prompt_payload, compute_payload_hash
from app.ai.providers import gemini as gemini_module
from app.ai.providers.base import LLMRequest
from app.ai.providers.gemini import GeminiProvider
from app.ai.providers.mock import MockLLMProvider, build_mock_report
from app.ai.schema import AIReportContent, AIReportDraft
from app.ai.validation import ReportValidationError, validate_report_content
from app.analysis.indicators import DailyBar
from app.analysis.snapshot import (
    BollingerBandsSnapshot,
    IndicatorsSnapshot,
    InstrumentIdentity,
    MacdSnapshot,
    MethodsSnapshot,
    ParametersSnapshot,
    PriceLevelZoneSnapshot,
    SupportResistanceParametersSnapshot,
    SupportResistanceSnapshot,
    TechnicalAnalysisSnapshot,
    build_snapshot,
)


def make_snapshot(
    *,
    sufficiency: str = "sufficient",
    generated_at: datetime | None = None,
) -> TechnicalAnalysisSnapshot:
    """Build a deterministic snapshot with one support and one resistance."""
    return TechnicalAnalysisSnapshot(
        instrument_id=42,
        symbol="AAPL",
        exchange="NASDAQ",
        currency="USD",
        timeframe="1d",
        as_of_bar_date=date(2024, 6, 3),
        last_close=100.0,
        price_basis="raw_ohlc",
        source_provider="yfinance",
        data_delay_note="test gecikmesi",
        bar_count=220,
        first_bar_date=date(2023, 7, 1),
        data_sufficiency=sufficiency,  # type: ignore[arg-type]
        warnings=[],
        indicators=IndicatorsSnapshot(
            sma_20=99.0,
            sma_50=98.0,
            sma_200=95.0,
            ema_12=99.5,
            ema_26=98.5,
            ema_50=97.0,
            rsi_14=55.0,
            macd=MacdSnapshot(line=1.2, signal=0.8, histogram=0.4),
            bollinger_bands=BollingerBandsSnapshot(basis=99.0, upper=104.0, lower=94.0),
            atr_14=2.0,
        ),
        support_resistance=SupportResistanceSnapshot(
            supports=[
                PriceLevelZoneSnapshot(
                    zone_low=96.0,
                    zone_high=98.0,
                    level=97.0,
                    touches=3,
                    strength=3,
                    last_touch_date=date(2024, 5, 20),
                )
            ],
            resistances=[
                PriceLevelZoneSnapshot(
                    zone_low=102.0,
                    zone_high=104.0,
                    level=103.0,
                    touches=2,
                    strength=2,
                    last_touch_date=date(2024, 5, 28),
                )
            ],
        ),
        methods=MethodsSnapshot(),
        parameters=ParametersSnapshot(
            sma_periods=[20, 50, 200],
            ema_periods=[12, 26, 50],
            rsi_period=14,
            macd_fast=12,
            macd_slow=26,
            macd_signal=9,
            bollinger_period=20,
            bollinger_multiplier=2.0,
            atr_period=14,
            support_resistance=SupportResistanceParametersSnapshot(
                pivot_left=5,
                pivot_right=5,
                lookback_bars=250,
                tolerance_percent=1.0,
                tolerance_atr_factor=0.5,
                max_levels_per_side=3,
            ),
        ),
        generated_at=generated_at or datetime(2024, 6, 3, 12, 0, 0),
    )


def make_content(snapshot: TechnicalAnalysisSnapshot | None = None) -> AIReportContent:
    snapshot = snapshot or make_snapshot()
    payload = build_prompt_payload(snapshot)
    return AIReportContent.model_validate(build_mock_report(payload))


def problems_for(content: AIReportContent, snapshot: TechnicalAnalysisSnapshot) -> list[str]:
    with pytest.raises(ReportValidationError) as excinfo:
        validate_report_content(content, snapshot)
    return [problem.code for problem in excinfo.value.problems]


# --- prompt payload -------------------------------------------------------


def test_payload_contains_compact_verified_fields() -> None:
    payload = build_prompt_payload(make_snapshot())
    assert payload["instrument"] == {"symbol": "AAPL", "exchange": "NASDAQ", "currency": "USD"}
    assert payload["timeframe"] == "1d"
    assert payload["as_of_bar_date"] == "2024-06-03"
    assert payload["last_close"] == 100.0
    assert payload["indicators"]["rsi_14"] == 55.0
    assert payload["support_resistance"]["supports"][0]["level"] == 97.0
    assert payload["pack_version"] == "1.0.0"


def test_payload_excludes_sensitive_and_raw_fields() -> None:
    serialized = json.dumps(build_prompt_payload(make_snapshot()), ensure_ascii=False)
    for forbidden in ('"instrument_id"', '"adj_close"', '"api_key"', '"ohlcv"', '"open"', ": 42"):
        assert forbidden not in serialized, forbidden


def test_payload_hash_is_deterministic_and_ignores_generated_at() -> None:
    first = build_prompt_payload(make_snapshot(generated_at=datetime(2024, 1, 1)))
    second = build_prompt_payload(make_snapshot(generated_at=datetime(2025, 1, 1)))
    assert first == second
    assert compute_payload_hash(first) == compute_payload_hash(second)
    assert len(compute_payload_hash(first)) == 64


def test_payload_from_real_snapshot_builder_has_no_raw_bars() -> None:
    bars = []
    for i in range(220):
        close_value = 100.0 + (i % 7)
        bars.append(
            DailyBar(
                bar_date=date.fromordinal(date(2024, 1, 1).toordinal() + i),
                open=close_value,
                high=close_value + 1.0,
                low=close_value - 1.0,
                close=close_value,
                volume=1000,
            )
        )
    snapshot = build_snapshot(
        InstrumentIdentity(1, "MSFT", "NASDAQ", "USD"),
        bars,
        source_provider="yfinance",
        data_delay_note=None,
        generated_at=datetime(2024, 8, 1),
    )
    payload = build_prompt_payload(snapshot)
    assert payload["data_quality"]["bar_count"] == 220
    serialized = json.dumps(payload)
    assert '"instrument_id"' not in serialized
    assert '"adj_close"' not in serialized


# --- schemas --------------------------------------------------------------


def test_draft_schema_requires_all_fields_and_forbids_extras() -> None:
    payload = build_mock_report(build_prompt_payload(make_snapshot()))
    draft = AIReportDraft.model_validate(payload)
    assert draft.headline

    incomplete = dict(payload)
    del incomplete["conclusion"]
    with pytest.raises(ValidationError):
        AIReportDraft.model_validate(incomplete)

    with pytest.raises(ValidationError):
        AIReportDraft.model_validate({**payload, "unexpected": "alan"})


def test_content_schema_adds_version_and_language_defaults() -> None:
    content = make_content()
    assert content.schema_version == "1.0.0"
    assert content.language == "tr"


def test_content_schema_rejects_too_short_text() -> None:
    data = make_content().model_dump(mode="json")
    data["headline"] = "kısa"
    with pytest.raises(ValidationError):
        AIReportContent.model_validate(data)


def test_draft_schema_has_no_string_length_constraints_for_gemini() -> None:
    schema_text = json.dumps(AIReportDraft.model_json_schema())
    for ignored in ("minLength", "maxLength", '"default"', '"const"'):
        assert ignored not in schema_text, ignored
    assert "minItems" in schema_text and "maxItems" in schema_text


# --- semantic validation --------------------------------------------------


def test_mock_report_passes_validation_on_sufficient_data() -> None:
    snapshot = make_snapshot()
    validate_report_content(make_content(snapshot), snapshot)


def test_mock_report_passes_validation_on_partial_data_with_limitations() -> None:
    snapshot = make_snapshot(sufficiency="partial")
    validate_report_content(make_content(snapshot), snapshot)


def test_as_of_date_mismatch_is_rejected() -> None:
    snapshot = make_snapshot()
    content = make_content(snapshot)
    tampered = content.model_copy(update={"as_of_bar_date": date(2024, 1, 2)})
    assert "as_of_date_mismatch" in problems_for(tampered, snapshot)


def test_invented_free_text_price_is_rejected() -> None:
    snapshot = make_snapshot()
    content = make_content(snapshot)
    tampered = content.model_copy(
        update={
            "overall_view": (
                content.overall_view + " Fiyatın 999,99 seviyesine ulaşması beklenebilir."
            )
        }
    )
    assert "numeric_claim_unverified" in problems_for(tampered, snapshot)


def test_plain_large_integer_price_in_free_text_is_rejected() -> None:
    snapshot = make_snapshot()
    content = make_content(snapshot)
    tampered = content.model_copy(
        update={
            "overall_view": content.overall_view + " Fiyatın 1234 seviyesine ulaşması beklenebilir."
        }
    )
    assert "numeric_claim_unverified" in problems_for(tampered, snapshot)


def test_letter_attached_price_in_free_text_is_rejected() -> None:
    snapshot = make_snapshot()
    content = make_content(snapshot)
    tampered = content.model_copy(
        update={
            "overall_view": content.overall_view
            + " Beklenti USD999,99 seviyesidir ve dikkatle izlenmelidir."
        }
    )
    assert "numeric_claim_unverified" in problems_for(tampered, snapshot)


def test_verified_price_in_free_text_is_allowed() -> None:
    snapshot = make_snapshot()
    content = make_content(snapshot)
    tampered = content.model_copy(
        update={"overall_view": content.overall_view + " Son kapanış 100,00 civarındadır."}
    )
    validate_report_content(tampered, snapshot)


def test_percentage_in_range_and_indicator_periods_are_allowed() -> None:
    snapshot = make_snapshot()
    content = make_content(snapshot)
    tampered = content.model_copy(
        update={
            "overall_view": (
                content.overall_view
                + " SMA 200 ve RSI 14 göstergeleri, yüzde 15 gibi sınırlı bir sapmaya "
                "işaret ediyor."
            )
        }
    )
    validate_report_content(tampered, snapshot)


def test_percentage_out_of_range_is_rejected() -> None:
    snapshot = make_snapshot()
    content = make_content(snapshot)
    tampered = content.model_copy(
        update={"overall_view": content.overall_view + " Getiri yüzde 150 olabilir."}
    )
    assert "percent_out_of_range" in problems_for(tampered, snapshot)


def test_invented_date_in_free_text_is_rejected() -> None:
    snapshot = make_snapshot()
    content = make_content(snapshot)
    tampered = content.model_copy(
        update={"overall_view": content.overall_view + " 12.05.2024 tarihinde kırılım olabilir."}
    )
    assert "date_reference_unmatched" in problems_for(tampered, snapshot)


def test_verified_date_in_free_text_is_allowed() -> None:
    snapshot = make_snapshot()
    content = make_content(snapshot)
    tampered = content.model_copy(
        update={"overall_view": content.overall_view + " 03.06.2024 verisiyle değerlendiriliyor."}
    )
    validate_report_content(tampered, snapshot)


def test_fake_support_level_is_rejected() -> None:
    snapshot = make_snapshot()
    content = make_content(snapshot)
    reference = content.support_resistance.key_supports[0].model_copy(update={"level": 55.5})
    tampered = content.model_copy(
        update={
            "support_resistance": content.support_resistance.model_copy(
                update={"key_supports": [reference]}
            )
        }
    )
    assert "price_reference_unmatched" in problems_for(tampered, snapshot)


def test_support_level_inside_zone_is_allowed() -> None:
    snapshot = make_snapshot()
    content = make_content(snapshot)
    reference = content.support_resistance.key_supports[0].model_copy(update={"level": 97.5})
    tampered = content.model_copy(
        update={
            "support_resistance": content.support_resistance.model_copy(
                update={"key_supports": [reference]}
            )
        }
    )
    validate_report_content(tampered, snapshot)


def test_prohibited_advice_phrase_is_rejected() -> None:
    snapshot = make_snapshot()
    content = make_content(snapshot)
    tampered = content.model_copy(
        update={"conclusion": content.conclusion + " Bu hisse kesin yükselecek diyebiliriz."}
    )
    assert "prohibited_advice" in problems_for(tampered, snapshot)


def test_partial_data_without_limitations_is_rejected() -> None:
    snapshot = make_snapshot(sufficiency="partial")
    content = make_content(snapshot).model_copy(update={"data_limitations": None})
    assert "missing_data_limitations" in problems_for(content, snapshot)


# --- markdown -------------------------------------------------------------


def test_markdown_contains_all_sections_and_disclaimer() -> None:
    snapshot = make_snapshot()
    markdown = render_report_markdown(
        make_content(snapshot),
        snapshot,
        model_name="mock-model",
        provider_name="mock",
        prompt_version="m4-report-v1",
    )
    for heading in (
        "Genel Değerlendirme",
        "Trend Analizi",
        "Momentum Analizi",
        "Volatilite Değerlendirmesi",
        "Destek ve Direnç Değerlendirmesi",
        "Olumlu Sinyaller",
        "Riskler",
        "Çelişen Sinyaller",
        "Olası Senaryolar",
        "Sonuç",
    ):
        assert heading in markdown, heading
    assert DISCLAIMER in markdown
    assert "03.06.2024" in markdown


def test_markdown_escapes_html_in_model_text() -> None:
    snapshot = make_snapshot()
    content = make_content(snapshot).model_copy(
        update={"headline": "<script>alert(1)</script> başlık"}
    )
    markdown = render_report_markdown(
        content, snapshot, model_name="m", provider_name="mock", prompt_version="v1"
    )
    assert "<script>" not in markdown
    assert "&lt;script&gt;" in markdown


def test_markdown_shows_data_limitations_when_present() -> None:
    snapshot = make_snapshot(sufficiency="partial")
    markdown = render_report_markdown(
        make_content(snapshot),
        snapshot,
        model_name="m",
        provider_name="mock",
        prompt_version="v1",
    )
    assert "Veri Sınırlamaları" in markdown


# --- mock provider --------------------------------------------------------


def test_mock_provider_returns_schema_valid_report() -> None:
    provider = MockLLMProvider()
    payload = build_prompt_payload(make_snapshot())
    result = asyncio.run(
        provider.generate(
            LLMRequest(
                model="mock-model",
                system_instruction="sys",
                payload=payload,
                user_instruction="u",
                response_schema=AIReportDraft,
            )
        )
    )
    assert provider.calls == 1
    AIReportDraft.model_validate(result.content)


def test_mock_provider_raises_configured_failure() -> None:
    provider = MockLLMProvider(failure=LLMTimeoutError("timeout"))
    with pytest.raises(LLMTimeoutError):
        asyncio.run(
            provider.generate(
                LLMRequest(
                    model="m",
                    system_instruction="s",
                    payload={"x": 1},
                    user_instruction="u",
                    response_schema=AIReportDraft,
                )
            )
        )


# --- gemini provider (fake SDK client, no network) ------------------------


class FakeInteractions:
    def __init__(self, response: Any = None, error: Exception | None = None) -> None:
        self._response = response
        self._error = error
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self._error is not None:
            raise self._error
        return self._response


class FakeClient:
    def __init__(self, response: Any = None, error: Exception | None = None) -> None:
        self.aio = SimpleNamespace(interactions=FakeInteractions(response, error))
        self.closed = False

    def close(self) -> None:
        self.closed = True


def make_interaction(
    payload: dict[str, Any] | None = None,
    *,
    status: str = "completed",
    text: str | None = None,
) -> Any:
    return SimpleNamespace(
        status=status,
        output_text=json.dumps(payload) if (text is None and payload is not None) else text,
        usage=SimpleNamespace(total_input_tokens=10, total_output_tokens=20),
    )


def make_api_error(
    code: int,
    status_text: str,
    *,
    request_id: str | None = None,
    secret: str = "SECRET_TOKEN_XYZ",
) -> genai_errors.APIError:
    headers = {"x-request-id": request_id} if request_id else {}
    response = SimpleNamespace(headers=headers, status_code=code)
    return genai_errors.APIError(
        code,
        {"error": {"message": f"{secret} ile gecersiz istek", "status": status_text}},
        response=response,
    )


def make_request() -> LLMRequest:
    return LLMRequest(
        model="gemini-test",
        system_instruction="sys",
        payload={"a": 1},
        user_instruction="yorumla",
        response_schema=AIReportDraft,
    )


def provider_with(client: FakeClient) -> GeminiProvider:
    return GeminiProvider(
        api_key="test-key",
        model="gemini-test",
        client_factory=lambda _key, _timeout: client,
    )


def test_gemini_provider_requires_configuration() -> None:
    provider = GeminiProvider(api_key=None, model="gemini-test")
    with pytest.raises(LLMConfigurationError):
        asyncio.run(provider.generate(make_request()))


def test_gemini_provider_parses_structured_response() -> None:
    payload = build_mock_report(build_prompt_payload(make_snapshot()))
    client = FakeClient(response=make_interaction(payload))
    result = asyncio.run(provider_with(client).generate(make_request()))
    assert result.content == payload
    assert result.model_name == "gemini-test"
    assert result.input_tokens == 10
    assert result.output_tokens == 20
    assert result.finish_reason == "completed"
    assert client.closed is True
    sent = client.aio.interactions.calls[0]
    assert sent["model"] == "gemini-test"
    assert sent["store"] is False
    response_format = sent["response_format"]
    assert response_format["type"] == "text"
    assert response_format["mime_type"] == "application/json"
    schema = response_format["schema"]
    assert isinstance(schema, dict)
    assert "headline" in schema["properties"]
    assert "additionalProperties" not in json.dumps(schema)
    assert "additional_properties" not in json.dumps(schema)
    assert sent["system_instruction"] == "sys"
    assert sent["generation_config"] == {
        "thinking_level": "medium",
        "max_output_tokens": 8192,
    }
    assert "temperature" not in sent
    assert "temperature" not in sent["generation_config"]


def test_gemini_provider_uses_configured_thinking_and_token_budget() -> None:
    payload = build_mock_report(build_prompt_payload(make_snapshot()))
    client = FakeClient(response=make_interaction(payload))
    provider = GeminiProvider(
        api_key="test-key",
        model="gemini-test",
        thinking_level="HIGH",
        max_output_tokens=16384,
        client_factory=lambda _key, _timeout: client,
    )
    asyncio.run(provider.generate(make_request()))
    sent = client.aio.interactions.calls[0]
    assert sent["generation_config"] == {
        "thinking_level": "high",
        "max_output_tokens": 16384,
    }


def test_gemini_provider_rejects_unknown_thinking_level() -> None:
    with pytest.raises(ValueError):
        GeminiProvider(api_key="test-key", model="gemini-test", thinking_level="turbo")


def test_gemini_response_schema_strips_additional_properties() -> None:
    schema = gemini_module._gemini_response_schema(AIReportDraft)
    serialized = json.dumps(schema)

    # extra="forbid" on the Pydantic draft models emits additionalProperties,
    # which GenerateContent rejects with 400 INVALID_ARGUMENT at every depth.
    assert "additionalProperties" not in serialized
    assert "additional_properties" not in serialized
    assert "headline" in schema["properties"]
    assert schema["properties"]["trend"] == {"$ref": "#/$defs/TrendDraft"}
    # Nested models live under $defs and must be stripped as well.
    evidence = schema["$defs"]["TrendDraft"]["properties"]["evidence"]
    assert evidence["items"] == {"$ref": "#/$defs/EvidenceItemDraft"}
    assert set(schema["$defs"]["EvidenceItemDraft"]["properties"]) == {"title", "detail"}
    assert "additionalProperties" not in schema["$defs"]["EvidenceItemDraft"]


def test_draft_schema_still_rejects_extra_fields() -> None:
    payload = build_mock_report(build_prompt_payload(make_snapshot()))
    with pytest.raises(ValidationError):
        AIReportDraft.model_validate({**payload, "extra_field": "x"})


def test_gemini_provider_rejects_empty_response() -> None:
    response = make_interaction(status="completed", text="")
    with pytest.raises(LLMInvalidOutputError):
        asyncio.run(provider_with(FakeClient(response=response)).generate(make_request()))


def test_gemini_provider_rejects_truncated_response() -> None:
    response = make_interaction(status="incomplete", text="{}")
    with pytest.raises(LLMInvalidOutputError):
        asyncio.run(provider_with(FakeClient(response=response)).generate(make_request()))


def test_gemini_provider_rejects_budget_exceeded_response() -> None:
    response = make_interaction(status="budget_exceeded", text="{}")
    with pytest.raises(LLMInvalidOutputError):
        asyncio.run(provider_with(FakeClient(response=response)).generate(make_request()))


def test_gemini_provider_rejects_non_completed_status() -> None:
    response = make_interaction(status="failed", text="{}")
    with pytest.raises(LLMInvalidOutputError):
        asyncio.run(provider_with(FakeClient(response=response)).generate(make_request()))


def test_gemini_provider_rejects_non_json_output() -> None:
    response = make_interaction(text="json olmayan metin")
    with pytest.raises(LLMInvalidOutputError):
        asyncio.run(provider_with(FakeClient(response=response)).generate(make_request()))


def test_gemini_provider_rejects_non_object_json_output() -> None:
    response = make_interaction(text="[]")
    with pytest.raises(LLMInvalidOutputError):
        asyncio.run(provider_with(FakeClient(response=response)).generate(make_request()))


def test_gemini_provider_translates_timeout() -> None:
    client = FakeClient(error=TimeoutError("deadline"))
    with pytest.raises(LLMTimeoutError):
        asyncio.run(provider_with(client).generate(make_request()))
    assert client.closed is True


def test_gemini_provider_translates_rate_limit() -> None:
    error = genai_errors.APIError(
        429, {"error": {"message": "quota exceeded", "status": "RESOURCE_EXHAUSTED"}}
    )
    with pytest.raises(LLMRateLimitError):
        asyncio.run(provider_with(FakeClient(error=error)).generate(make_request()))


def test_gemini_provider_translates_auth_error() -> None:
    error = genai_errors.APIError(
        401, {"error": {"message": "API key not valid", "status": "UNAUTHENTICATED"}}
    )
    with pytest.raises(LLMAuthError):
        asyncio.run(provider_with(FakeClient(error=error)).generate(make_request()))


def test_gemini_provider_translates_generic_failure_without_leaking() -> None:
    client = FakeClient(error=RuntimeError("secret-token-123"))
    with pytest.raises(Exception) as excinfo:  # noqa: PT011 - provider error type checked below
        asyncio.run(provider_with(client).generate(make_request()))
    from app.ai.errors import LLMProviderError

    assert isinstance(excinfo.value, LLMProviderError)
    assert "secret-token-123" not in str(excinfo.value)


# --- gemini provider diagnostic logging (safe fields only) ----------------


def _logged(caplog: pytest.LogCaptureFixture) -> str:
    return "\n".join(record.getMessage() for record in caplog.records)


def test_provider_error_400_is_logged_safely_without_secrets(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from app.ai.errors import LLMProviderError

    error = make_api_error(400, "INVALID_ARGUMENT", request_id="req-abc-123")
    with (
        caplog.at_level(logging.WARNING, logger="app.ai.providers.gemini"),
        pytest.raises(LLMProviderError),
    ):
        asyncio.run(provider_with(FakeClient(error=error)).generate(make_request()))

    logged = _logged(caplog)
    assert "llm_provider_error" in logged
    assert "error_class=APIError" in logged
    assert "http_code=400" in logged
    assert "provider_status=INVALID_ARGUMENT" in logged
    assert "request_id=req-abc-123" in logged
    assert "SECRET_TOKEN_XYZ" not in logged
    assert "test-key" not in logged


def test_provider_error_401_is_logged_and_mapped_to_auth(
    caplog: pytest.LogCaptureFixture,
) -> None:
    error = make_api_error(401, "UNAUTHENTICATED", request_id="req-auth-1")
    with (
        caplog.at_level(logging.WARNING, logger="app.ai.providers.gemini"),
        pytest.raises(LLMAuthError),
    ):
        asyncio.run(provider_with(FakeClient(error=error)).generate(make_request()))

    logged = _logged(caplog)
    assert "http_code=401" in logged
    assert "provider_status=UNAUTHENTICATED" in logged
    assert "SECRET_TOKEN_XYZ" not in logged


def test_provider_error_429_is_logged_and_mapped_to_rate_limit(
    caplog: pytest.LogCaptureFixture,
) -> None:
    error = make_api_error(429, "RESOURCE_EXHAUSTED")
    with (
        caplog.at_level(logging.WARNING, logger="app.ai.providers.gemini"),
        pytest.raises(LLMRateLimitError),
    ):
        asyncio.run(provider_with(FakeClient(error=error)).generate(make_request()))

    logged = _logged(caplog)
    assert "http_code=429" in logged
    assert "provider_status=RESOURCE_EXHAUSTED" in logged
    assert "request_id=unknown" in logged


def test_provider_error_503_is_logged_safely(caplog: pytest.LogCaptureFixture) -> None:
    from app.ai.errors import LLMProviderError

    error = make_api_error(503, "UNAVAILABLE", request_id="req-503")
    with (
        caplog.at_level(logging.WARNING, logger="app.ai.providers.gemini"),
        pytest.raises(LLMProviderError),
    ):
        asyncio.run(provider_with(FakeClient(error=error)).generate(make_request()))

    logged = _logged(caplog)
    assert "http_code=503" in logged
    assert "provider_status=UNAVAILABLE" in logged
    assert "request_id=req-503" in logged
    assert "SECRET_TOKEN_XYZ" not in logged


def test_generic_provider_error_logs_class_only_without_secret(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from app.ai.errors import LLMProviderError

    client = FakeClient(error=RuntimeError("SECRET_TOKEN_XYZ patladi"))
    with (
        caplog.at_level(logging.WARNING, logger="app.ai.providers.gemini"),
        pytest.raises(LLMProviderError),
    ):
        asyncio.run(provider_with(client).generate(make_request()))

    logged = _logged(caplog)
    assert "error_class=RuntimeError" in logged
    assert "http_code=unknown" in logged
    assert "SECRET_TOKEN_XYZ" not in logged
    assert "test-key" not in logged


def test_logging_failure_does_not_mask_provider_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.ai.errors import LLMProviderError

    def broken_warning(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("logger bozuk")

    monkeypatch.setattr(gemini_module.logger, "warning", broken_warning)

    error = make_api_error(400, "INVALID_ARGUMENT", request_id="req-mask")
    with pytest.raises(LLMProviderError):
        asyncio.run(provider_with(FakeClient(error=error)).generate(make_request()))

    with pytest.raises(LLMProviderError):
        asyncio.run(
            provider_with(FakeClient(error=RuntimeError("asıl hata"))).generate(make_request())
        )
