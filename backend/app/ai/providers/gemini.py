"""Google Gen AI (`google-genai`) provider using the Interactions API.

Follows the current AI Studio guidance (D-013): a single stateless
(``store=False``) ``client.aio.interactions.create`` call with structured
output via ``response_format`` (JSON schema) and the thinking level controlled
by ``generation_config.thinking_level``.  Gemini 4 counts thinking tokens
against ``max_output_tokens``; the thinking level and output budget are
configurable (``GEMINI_THINKING_LEVEL`` / ``GEMINI_MAX_OUTPUT_TOKENS``,
defaults ``medium`` / 12288) for this bounded interpretation task.  The
ignored sampling parameters (``temperature``/``top_p``/``top_k``) are never
sent.

The provider owns SDK-specific concerns: timeout, error translation, safe
diagnostic logging, status/truncation handling, and JSON extraction.  It never
exposes raw SDK exceptions or the API key to callers.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable
from contextlib import suppress
from typing import Any

from google import genai
from google.genai import errors, types
from pydantic import BaseModel

try:
    from google.genai._interactions.core import error as interactions_errors
except Exception:  # pragma: no cover - SDK layout guard
    interactions_errors = None  # type: ignore[assignment]

from app.ai.errors import (
    LLMAuthError,
    LLMConfigurationError,
    LLMInvalidOutputError,
    LLMInvalidRequestError,
    LLMModelNotFoundError,
    LLMProviderError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
)
from app.ai.providers.base import LLMRequest, LLMResult

logger = logging.getLogger(__name__)

THINKING_LEVELS = ("minimal", "low", "medium", "high", "xhigh")
DEFAULT_THINKING_LEVEL = "medium"
_TRUNCATED_STATUSES = {"incomplete", "budget_exceeded"}

_UNSUPPORTED_SCHEMA_KEYS = ("additionalProperties", "additional_properties")


def _gemini_response_schema(schema_cls: type[BaseModel]) -> dict[str, Any]:
    """Return a structured-output-safe JSON schema for ``schema_cls``.

    Pydantic emits ``additionalProperties: false`` for ``extra="forbid"``
    models, but Gemini's schema parser rejects that keyword.  The transport
    schema therefore strips those keys recursively; the Pydantic class itself
    keeps strict validation for the response.
    """
    return _strip_schema_keys(schema_cls.model_json_schema())


def _strip_schema_keys(node: Any) -> Any:
    if isinstance(node, dict):
        return {
            key: _strip_schema_keys(value)
            for key, value in node.items()
            if key not in _UNSUPPORTED_SCHEMA_KEYS
        }
    if isinstance(node, list):
        return [_strip_schema_keys(item) for item in node]
    return node


def _default_client(api_key: str, timeout_ms: int) -> Any:
    """Create a real SDK client for one request (closed by the caller).

    ``attempts=1`` is explicit: the SDK must never silently retry a paid
    generation call (its HttpRetryOptions default would allow up to 5).
    """
    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=timeout_ms,
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )


class GeminiProvider:
    """Structured-output Gemini provider backed by the Interactions API."""

    name = "gemini"

    def __init__(
        self,
        *,
        api_key: str | None,
        model: str | None,
        timeout_seconds: int = 60,
        thinking_level: str = DEFAULT_THINKING_LEVEL,
        max_output_tokens: int | None = None,
        client_factory: Callable[[str, int], Any] | None = None,
    ) -> None:
        normalized_level = thinking_level.strip().lower()
        if normalized_level not in THINKING_LEVELS:
            raise ValueError(
                f"Geçersiz thinking_level: {thinking_level!r}; "
                f"desteklenen değerler: {', '.join(THINKING_LEVELS)}"
            )
        self.model_name = model or ""
        self._api_key = api_key
        self._timeout_seconds = timeout_seconds
        self._thinking_level = normalized_level
        self._max_output_tokens = max_output_tokens
        self._client_factory = client_factory or _default_client

    async def generate(self, request: LLMRequest) -> LLMResult:
        """Run one structured generation call and return normalized JSON."""
        if not self._api_key or not self.model_name:
            raise LLMConfigurationError(
                "AI raporu için GEMINI_API_KEY ve GEMINI_MODEL yapılandırılmalıdır."
            )

        timeout_ms = int(self._timeout_seconds * 1000)
        client = self._client_factory(self._api_key, timeout_ms)
        started = time.perf_counter()

        try:
            interaction = await asyncio.wait_for(
                client.aio.interactions.create(
                    model=self.model_name,
                    system_instruction=request.system_instruction,
                    input=_user_text(request),
                    store=False,
                    response_format={
                        "type": "text",
                        "mime_type": "application/json",
                        "schema": _gemini_response_schema(request.response_schema),
                    },
                    generation_config={
                        "thinking_level": self._thinking_level,
                        "max_output_tokens": (self._max_output_tokens or request.max_output_tokens),
                    },
                ),
                timeout=self._timeout_seconds + 5,
            )
        except TimeoutError as exc:
            _log_provider_error(exc)
            raise LLMTimeoutError("AI sağlayıcı zaman aşımına uğradı.") from exc
        except _api_error_types() as exc:
            _log_provider_error(exc)
            raise _translate_api_error(exc) from exc
        except Exception as exc:  # noqa: BLE001 - provider boundary translates all
            _log_provider_error(exc)
            type_name = type(exc).__name__.lower()
            if "timeout" in type_name:
                raise LLMTimeoutError("AI sağlayıcı zaman aşımına uğradı.") from exc
            if "connection" in type_name or "network" in type_name:
                raise LLMProviderError(
                    "AI sağlayıcısına ulaşılamadı veya bağlantı kurulamadı."
                ) from exc
            raise LLMProviderError("AI sağlayıcısı isteği tamamlayamadı.") from exc
        finally:
            _close_client(client)

        latency_ms = int((time.perf_counter() - started) * 1000)
        status = _interaction_status(interaction)
        if status in _TRUNCATED_STATUSES:
            raise LLMInvalidOutputError("AI sağlayıcı yanıtı token sınırında kesildi.")
        if status != "completed":
            raise LLMInvalidOutputError(
                f"AI sağlayıcı yanıtı tamamlanmadı ({status or 'unknown'})."
            )

        content = _extract_content(interaction)
        input_tokens, output_tokens = _usage(interaction)
        return LLMResult(
            content=content,
            model_name=self.model_name,
            finish_reason=status,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=latency_ms,
        )


def _user_text(request: LLMRequest) -> str:
    payload_json = json.dumps(request.payload, ensure_ascii=False, sort_keys=True)
    return f"{request.user_instruction}\n\n```json\n{payload_json}\n```"


def _api_error_types() -> tuple[type[BaseException], ...]:
    """Return both public and Interactions SDK API error base classes."""
    types_found: tuple[type[BaseException], ...] = (errors.APIError,)
    if interactions_errors is not None:
        interaction_base = getattr(interactions_errors, "APIError", None)
        if isinstance(interaction_base, type) and issubclass(interaction_base, BaseException):
            types_found = (*types_found, interaction_base)
    return types_found


def _error_status_code(exc: BaseException) -> int | None:
    for attribute in ("code", "status_code"):
        value = getattr(exc, attribute, None)
        if isinstance(value, int):
            return value
    response = getattr(exc, "response", None)
    status_code = getattr(response, "status_code", None)
    if isinstance(status_code, int):
        return status_code
    return None


def _translate_api_error(exc: BaseException) -> Exception:
    code = _error_status_code(exc)
    raw_message = getattr(exc, "message", None)
    if raw_message is None:
        raw_message = getattr(exc, "body", None) or ""
    message = str(raw_message).lower()
    type_name = type(exc).__name__.lower()
    if "timeout" in type_name or "timed out" in message:
        return LLMTimeoutError("AI sağlayıcı zaman aşımına uğradı.")
    if "connection" in type_name or "no response" in message:
        return LLMProviderError("AI sağlayıcısına ulaşılamadı veya bağlantı kurulamadı.")
    if code in (401, 403) or "api key" in message or "unauthenticated" in message:
        return LLMAuthError("AI sağlayıcı kimlik doğrulaması başarısız.")
    if code == 429 or "quota" in message or "rate limit" in message:
        return LLMRateLimitError(
            "AI sağlayıcı istek limiti aşıldı; lütfen biraz sonra tekrar deneyin."
        )
    if code in (408, 504) or "timeout" in message or "deadline" in message:
        return LLMTimeoutError("AI sağlayıcı zaman aşımına uğradı.")
    if code == 404 or "not found" in message or "unsupported model" in message:
        return LLMModelNotFoundError(
            "AI modeli bulunamadı veya bu model desteklenmiyor (HTTP 404); "
            "GEMINI_MODEL ayarını kontrol edin."
        )
    if code == 400 or "invalid argument" in message or "invalid_argument" in message:
        return LLMInvalidRequestError(
            "AI sağlayıcısı isteği geçersiz buldu (HTTP 400); "
            "istek şeması veya içeriği sağlayıcı tarafından reddedildi."
        )
    if (
        (isinstance(code, int) and code >= 500)
        or "unavailable" in message
        or "overloaded" in message
    ):
        status = code if isinstance(code, int) else "bilinmiyor"
        return LLMUnavailableError(
            f"AI sağlayıcısı geçici olarak kullanılamıyor (HTTP {status}); "
            "lütfen biraz sonra tekrar deneyin."
        )
    status = code if isinstance(code, int) else "bilinmiyor"
    return LLMProviderError(f"AI sağlayıcısı isteği tamamlayamadı (HTTP {status}).")


def _interaction_status(interaction: Any) -> str:
    status = getattr(interaction, "status", None)
    if status is None:
        return ""
    value = getattr(status, "value", status)
    if not isinstance(value, str):
        value = getattr(status, "name", None) or str(status)
    return value.lower().split(".")[-1]


def _extract_content(interaction: Any) -> dict[str, Any]:
    try:
        text = getattr(interaction, "output_text", None)
    except Exception:  # noqa: BLE001 - SDK may raise for failed/empty interactions
        text = None
    if not isinstance(text, str) or not text.strip():
        raise LLMInvalidOutputError("AI sağlayıcı boş yanıt döndürdü.")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LLMInvalidOutputError("AI sağlayıcı geçerli JSON üretmedi.") from exc
    if not isinstance(payload, dict):
        raise LLMInvalidOutputError("AI sağlayıcı beklenen JSON nesnesini üretmedi.")
    return payload


def _usage(interaction: Any) -> tuple[int | None, int | None]:
    usage = getattr(interaction, "usage", None)
    if usage is None:
        return None, None
    return (
        getattr(usage, "total_input_tokens", None),
        getattr(usage, "total_output_tokens", None),
    )


def _log_provider_error(exc: BaseException) -> None:
    """Log safe diagnostic fields only; never mask the original error.

    Logs the exception class, HTTP/provider status codes, and request id when
    available.  Error messages, response bodies, headers (other than the
    request id), and the API key are never logged.
    """
    with suppress(Exception):
        error_class = type(exc).__name__
        code = getattr(exc, "code", None)
        response = getattr(exc, "response", None)
        if not isinstance(code, int):
            status_code = getattr(response, "status_code", None)
            code = status_code if isinstance(status_code, int) else "unknown"
        provider_status = _sanitize_token(getattr(exc, "status", None)) or "unknown"
        if provider_status == "unknown":
            provider_status = _status_from_error_body(getattr(exc, "body", None))
        request_id = "unknown"
        headers = getattr(response, "headers", None)
        if headers is not None:
            for header_name in ("x-request-id", "x-goog-request-id", "request-id"):
                try:
                    value = headers.get(header_name)
                except Exception:  # noqa: BLE001 - diagnostic only
                    value = None
                if value:
                    request_id = _sanitize_token(value) or "unknown"
                    break
        logger.warning(
            "llm_provider_error error_class=%s http_code=%s provider_status=%s request_id=%s",
            error_class,
            code,
            provider_status,
            request_id,
        )


def _sanitize_token(value: Any) -> str:
    if value is None:
        return ""
    cleaned = "".join(char if (char.isalnum() or char in "._-") else "_" for char in str(value))
    return cleaned[:128]


def _status_from_error_body(body: Any) -> str:
    """Extract only a short provider status token from a structured error body."""
    if isinstance(body, str):
        try:
            parsed = json.loads(body)
        except (ValueError, TypeError):
            return "unknown"
        body = parsed
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            status = error.get("status")
            token = _sanitize_token(status)
            if token:
                return token
        status = body.get("status")
        token = _sanitize_token(status)
        if token:
            return token
    return "unknown"


def _close_client(client: Any) -> None:
    close = getattr(client, "close", None)
    if callable(close):
        with suppress(Exception):
            close()
