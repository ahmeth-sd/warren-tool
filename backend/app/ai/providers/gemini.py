"""Google Gen AI (`google-genai`) provider using structured output.

Uses the GenerateContent API (``client.aio.models.generate_content``) with
JSON structured output via ``response_schema`` — the officially supported
path for ``gemini-2.5-flash``.  (The Interactions API used for
``gemini-4-hydrogen`` returned provider 503s in real calls; see D-011/D-012.)
A single stateless call is made per report.  The provider owns SDK-specific
concerns: timeout, error translation, safe diagnostic logging,
empty/truncated response detection, and JSON extraction.  It never exposes
raw SDK exceptions or the API key to callers.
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

from app.ai.errors import (
    LLMAuthError,
    LLMConfigurationError,
    LLMInvalidOutputError,
    LLMProviderError,
    LLMRateLimitError,
    LLMTimeoutError,
)
from app.ai.providers.base import LLMRequest, LLMResult

logger = logging.getLogger(__name__)

_BLOCKED_FINISH_REASONS = {
    "SAFETY",
    "RECITATION",
    "BLOCKLIST",
    "PROHIBITED_CONTENT",
    "SPII",
    "IMAGE_SAFETY",
}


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
    """Structured-output Gemini provider with safe error translation."""

    name = "gemini"

    def __init__(
        self,
        *,
        api_key: str | None,
        model: str | None,
        timeout_seconds: int = 60,
        client_factory: Callable[[str, int], Any] | None = None,
    ) -> None:
        self.model_name = model or ""
        self._api_key = api_key
        self._timeout_seconds = timeout_seconds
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
            response = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=self.model_name,
                    contents=_user_text(request),
                    config=types.GenerateContentConfig(
                        system_instruction=request.system_instruction,
                        response_mime_type="application/json",
                        response_schema=request.response_schema,
                        temperature=request.temperature,
                        max_output_tokens=request.max_output_tokens,
                    ),
                ),
                timeout=self._timeout_seconds + 5,
            )
        except TimeoutError as exc:
            _log_provider_error(exc)
            raise LLMTimeoutError("AI sağlayıcı zaman aşımına uğradı.") from exc
        except errors.APIError as exc:
            _log_provider_error(exc)
            raise _translate_api_error(exc) from exc
        except Exception as exc:  # noqa: BLE001 - provider boundary translates all
            _log_provider_error(exc)
            if "timeout" in type(exc).__name__.lower():
                raise LLMTimeoutError("AI sağlayıcı zaman aşımına uğradı.") from exc
            raise LLMProviderError("AI sağlayıcısına ulaşılamadı.") from exc
        finally:
            _close_client(client)

        latency_ms = int((time.perf_counter() - started) * 1000)
        finish_reason = _finish_reason(response)
        if finish_reason in _BLOCKED_FINISH_REASONS:
            raise LLMInvalidOutputError(
                f"AI sağlayıcı yanıtı güvenlik nedeniyle tamamlanmadı ({finish_reason})."
            )
        if finish_reason == "MAX_TOKENS":
            raise LLMInvalidOutputError("AI sağlayıcı yanıtı token sınırında kesildi.")

        content = _extract_content(response)
        input_tokens, output_tokens = _usage(response)
        return LLMResult(
            content=content,
            model_name=self.model_name,
            finish_reason=finish_reason,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=latency_ms,
        )


def _user_text(request: LLMRequest) -> str:
    payload_json = json.dumps(request.payload, ensure_ascii=False, sort_keys=True)
    return f"{request.user_instruction}\n\n```json\n{payload_json}\n```"


def _translate_api_error(exc: errors.APIError) -> Exception:
    code = getattr(exc, "code", None)
    message = str(getattr(exc, "message", "") or "").lower()
    if code in (401, 403) or "api key" in message or "unauthenticated" in message:
        return LLMAuthError("AI sağlayıcı kimlik doğrulaması başarısız.")
    if code == 429 or "quota" in message or "rate limit" in message:
        return LLMRateLimitError("AI sağlayıcı istek limiti aşıldı.")
    if code in (408, 504) or "timeout" in message or "deadline" in message:
        return LLMTimeoutError("AI sağlayıcı zaman aşımına uğradı.")
    return LLMProviderError("AI sağlayıcısı isteği tamamlayamadı.")


def _finish_reason(response: Any) -> str | None:
    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        return None
    reason = getattr(candidates[0], "finish_reason", None)
    if reason is None:
        return None
    name = getattr(reason, "name", None)
    if isinstance(name, str):
        return name
    return str(reason).split(".")[-1]


def _extract_content(response: Any) -> dict[str, Any]:
    parsed = getattr(response, "parsed", None)
    if isinstance(parsed, BaseModel):
        return parsed.model_dump(mode="json")
    if isinstance(parsed, dict):
        return parsed

    text = _response_text(response)
    if not text:
        raise LLMInvalidOutputError("AI sağlayıcı boş yanıt döndürdü.")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LLMInvalidOutputError("AI sağlayıcı geçerli JSON üretmedi.") from exc
    if not isinstance(payload, dict):
        raise LLMInvalidOutputError("AI sağlayıcı beklenen JSON nesnesini üretmedi.")
    return payload


def _response_text(response: Any) -> str:
    try:
        text = getattr(response, "text", None)
    except Exception:  # noqa: BLE001 - SDK raises for blocked/empty candidates
        return ""
    return text if isinstance(text, str) else ""


def _usage(response: Any) -> tuple[int | None, int | None]:
    usage = getattr(response, "usage_metadata", None)
    if usage is None:
        return None, None
    return (
        getattr(usage, "prompt_token_count", None),
        getattr(usage, "candidates_token_count", None),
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


def _close_client(client: Any) -> None:
    close = getattr(client, "close", None)
    if callable(close):
        with suppress(Exception):
            close()
