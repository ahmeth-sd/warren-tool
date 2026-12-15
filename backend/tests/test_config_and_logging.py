"""Tests for environment configuration, SecretStr protection, and log redaction."""

import logging

import pytest

from app.core.config import Settings, get_settings
from app.core.logging import REDACTED, configure_logging


def test_settings_read_environment_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("LOG_LEVEL", "WARNING")
    monkeypatch.setenv("MARKET_DATA_CACHE_TTL_HOURS", "12")
    monkeypatch.setenv("GEMINI_API_KEY", "test-secret-value-12345")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-test-model")
    monkeypatch.setenv("GEMINI_THINKING_LEVEL", "HIGH")
    monkeypatch.setenv("GEMINI_MAX_OUTPUT_TOKENS", "16384")
    get_settings.cache_clear()

    settings = Settings(_env_file=None)

    assert settings.app_env == "staging"
    assert settings.log_level == "WARNING"
    assert settings.market_data_cache_ttl_hours == 12
    assert settings.gemini_model == "gemini-test-model"
    assert settings.gemini_thinking_level == "high"
    assert settings.gemini_max_output_tokens == 16384
    assert settings.gemini_api_key is not None
    assert settings.gemini_api_key.get_secret_value() == "test-secret-value-12345"
    assert "test-secret-value-12345" not in repr(settings)
    assert "test-secret-value-12345" not in str(settings)


def test_settings_allow_missing_or_blank_gemini_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "   ")
    monkeypatch.setenv("GEMINI_MODEL", "")

    settings = Settings(_env_file=None)

    assert settings.gemini_api_key is None
    assert settings.gemini_model is None
    assert settings.gemini_thinking_level == "medium"
    assert settings.gemini_max_output_tokens == 12288
    assert settings.get_secret_values() == ()


def test_configured_gemini_key_is_included_in_log_redaction_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-secret-for-redaction-42")

    settings = Settings(_env_file=None)

    # The lifespan wires these values into the log filter, so the real API key
    # must be present here whenever it is configured.
    assert settings.get_secret_values() == ("gemini-secret-for-redaction-42",)


def test_logging_redacts_secrets_and_avoids_duplicate_handlers(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_value = "my-super-secret-gemini-token-9876"
    logger = configure_logging(
        level="INFO",
        secrets=(secret_value,),
        logger_name="marketscope.test_redaction",
    )
    configure_logging(
        level="INFO",
        secrets=(secret_value,),
        logger_name="marketscope.test_redaction",
    )

    assert len(logger.handlers) == 1

    # Propagate temporarily for pytest caplog capture while preserving filter behavior.
    logger.propagate = True
    try:
        with caplog.at_level(logging.INFO, logger="marketscope.test_redaction"):
            logger.info("Configured key=%s", secret_value)
            logger.info("Google key AIzaSyDummySecretPattern1234567890")
            logger.info("Auth header Bearer top.secret.jwt.token")
    finally:
        logger.propagate = False

    combined = "\n".join(record.getMessage() for record in caplog.records)
    assert secret_value not in combined
    assert "AIzaSyDummySecretPattern1234567890" not in combined
    assert "top.secret.jwt.token" not in combined
    assert combined.count(REDACTED) >= 3
