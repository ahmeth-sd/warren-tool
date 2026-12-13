"""Centralized logging configuration with sensitive-data redaction."""

import logging
import re
from collections.abc import Iterable

REDACTED = "***REDACTED***"

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"AIza[0-9A-Za-z_-]{10,}"),
    re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._\-]+"),
    re.compile(r"(?i)((?:api[_-]?key|secret|token|password)\s*[:=]\s*)[^\s,;\"']+"),
)


def mask_sensitive_text(text: str, known_secrets: Iterable[str] = ()) -> str:
    """Mask known secrets and common credential patterns in text."""
    masked = text
    for secret in known_secrets:
        if secret and len(secret) >= 4:
            masked = masked.replace(secret, REDACTED)

    masked = _SECRET_PATTERNS[0].sub(REDACTED, masked)
    masked = _SECRET_PATTERNS[1].sub(rf"\1{REDACTED}", masked)
    masked = _SECRET_PATTERNS[2].sub(rf"\1{REDACTED}", masked)
    return masked


class SensitiveDataFilter(logging.Filter):
    """Logging filter that redacts configured secrets and credential patterns."""

    def __init__(self, known_secrets: Iterable[str] = ()) -> None:
        super().__init__()
        self.known_secrets: tuple[str, ...] = tuple(s for s in known_secrets if s and len(s) >= 4)

    def update_secrets(self, known_secrets: Iterable[str]) -> None:
        """Update secret values tracked for redaction."""
        self.known_secrets = tuple(s for s in known_secrets if s and len(s) >= 4)

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
        except Exception:
            rendered = str(record.msg)
        record.msg = mask_sensitive_text(rendered, self.known_secrets)
        record.args = None
        return True


def configure_logging(
    level: str = "INFO",
    secrets: Iterable[str] = (),
    logger_name: str = "marketscope",
) -> logging.Logger:
    """Configure application logger idempotently without duplicating handlers."""
    logger = logging.getLogger(logger_name)
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logger.setLevel(numeric_level)
    logger.propagate = False

    existing_filter = next(
        (f for f in logger.filters if isinstance(f, SensitiveDataFilter)),
        None,
    )
    if existing_filter is not None:
        existing_filter.update_secrets(secrets)
    else:
        logger.addFilter(SensitiveDataFilter(secrets))

    if not any(getattr(h, "_marketscope_handler", False) for h in logger.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")
        )
        handler._marketscope_handler = True  # type: ignore[attr-defined]
        logger.addHandler(handler)

    for handler in logger.handlers:
        handler.setLevel(numeric_level)
        if not any(isinstance(f, SensitiveDataFilter) for f in handler.filters):
            handler.addFilter(SensitiveDataFilter(secrets))
        else:
            for flt in handler.filters:
                if isinstance(flt, SensitiveDataFilter):
                    flt.update_secrets(secrets)

    return logger
