"""Provider-independent LLM contracts."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import BaseModel


@dataclass(frozen=True, slots=True)
class LLMRequest:
    """One stateless structured-output request."""

    model: str
    system_instruction: str
    payload: dict[str, Any]
    user_instruction: str
    response_schema: type[BaseModel]
    # Gemini 4 counts thinking tokens against max_output_tokens; keep enough
    # headroom for a full structured report plus configured reasoning.
    max_output_tokens: int = 8192
    # Kept for provider-agnostic callers; Gemini 4 ignores sampling parameters.
    temperature: float = 0.2
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class LLMResult:
    """Validated-by-shape provider result (semantic validation happens later)."""

    content: dict[str, Any]
    model_name: str
    finish_reason: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: int = 0


class LLMProvider(Protocol):
    """Minimal provider interface used by the AI report service."""

    name: str
    model_name: str

    async def generate(self, request: LLMRequest) -> LLMResult:
        """Return a structured JSON object for ``request``."""
        ...
