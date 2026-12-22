"""Provider-independent LLM error types.

Routes translate these types into HTTP status codes; raw SDK exceptions never
leave the provider layer.
"""


class LLMError(Exception):
    """Base error for LLM report generation."""


class LLMConfigurationError(LLMError):
    """Raised when the LLM provider is not configured (missing key or model)."""


class LLMProviderError(LLMError):
    """Raised when the provider cannot be reached or returns a failure."""


class LLMAuthError(LLMProviderError):
    """Raised when the provider rejects the API credentials."""


class LLMUnavailableError(LLMProviderError):
    """Raised when the provider is temporarily unavailable or overloaded."""


class LLMInvalidRequestError(LLMProviderError):
    """Raised when the provider rejects the request schema or arguments."""


class LLMModelNotFoundError(LLMProviderError):
    """Raised when the configured model does not exist or is unsupported."""


class LLMRateLimitError(LLMProviderError):
    """Raised when the provider reports a rate limit."""


class LLMTimeoutError(LLMError):
    """Raised when the provider does not answer within the configured timeout."""


class LLMInvalidOutputError(LLMError):
    """Raised when the provider response is empty, truncated, or not valid JSON."""
