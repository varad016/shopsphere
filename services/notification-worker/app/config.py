from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuration loaded exclusively from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    service_name: str = Field(default="notification-worker")
    host: str = Field(default="0.0.0.0")
    port: int = Field(default=8004, ge=1, le=65535)
    log_level: str = Field(default="INFO")

    database_url: str = Field(...)
    db_schema: str = Field(default="notifications")
    db_pool_size: int = Field(default=5, ge=1)
    db_max_overflow: int = Field(default=5, ge=0)

    sqs_queue_url: str = Field(...)
    sqs_endpoint_url: str | None = Field(default=None)
    aws_region: str | None = Field(default=None)
    sqs_wait_time_seconds: int = Field(default=10, ge=0, le=20)
    sqs_max_messages: int = Field(default=10, ge=1, le=10)

    consumer_enabled: bool = Field(default=True)
    shutdown_grace_seconds: float = Field(default=15.0, gt=0.0)

    @field_validator("sqs_endpoint_url", "aws_region", mode="before")
    @classmethod
    def empty_str_to_none(cls, value: str | None) -> str | None:
        if isinstance(value, str) and not value.strip():
            return None
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached service settings."""
    return Settings()
