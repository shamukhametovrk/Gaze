"""Environment based configuration for the Gaze API."""

from functools import lru_cache

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "sqlite:////data/gaze.sqlite3"
    initial_password: SecretStr | None = None

    cookie_secure: bool = True
    cookie_name: str = "gaze_session"
    cookie_path: str = "/api"

    clickhouse_url: str = "http://clickhouse:8123"
    clickhouse_db: str = "gaze"
    clickhouse_user: str = "default"
    clickhouse_password: SecretStr = SecretStr("")

    api_prefix: str = "/api"

    @field_validator("cookie_path")
    @classmethod
    def migrate_cookie_path(cls, value: str) -> str:
        # Existing installations may retain the old environment setting.
        return "/api" if value == "/api/v1" else value

    @field_validator("initial_password")
    @classmethod
    def validate_initial_password(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        if not 15 <= len(value.get_secret_value()) <= 128:
            raise ValueError("INITIAL_PASSWORD must contain 15 to 128 Unicode code points")
        return value


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings loaded from environment variables."""
    return Settings()
