"""Application configuration loaded from environment variables and .env."""

from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed application settings with secret protection."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "MarketScope AI"
    app_env: str = "development"
    log_level: str = "INFO"
    database_url: str = "sqlite:///./data/marketscope.db"
    market_data_cache_ttl_hours: int = Field(default=6, ge=1)

    # M4 asamasinda kullanilacak; M0-M3 boyunca zorunlu degildir.
    gemini_api_key: SecretStr | None = None
    gemini_model: str | None = None
    gemini_timeout_seconds: int = Field(default=60, ge=5, le=300)

    @field_validator("gemini_api_key", mode="before")
    @classmethod
    def _empty_secret_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("gemini_model", mode="before")
    @classmethod
    def _empty_str_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    def get_secret_values(self) -> tuple[str, ...]:
        """Return non-empty secret strings for log redaction."""
        secrets: list[str] = []
        if self.gemini_api_key is not None:
            raw = self.gemini_api_key.get_secret_value().strip()
            if raw:
                secrets.append(raw)
        return tuple(secrets)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
