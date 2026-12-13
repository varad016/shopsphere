from functools import lru_cache

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuration loaded exclusively from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    service_name: str = Field(default="order")
    host: str = Field(default="0.0.0.0")
    port: int = Field(default=8002, ge=1, le=65535)
    log_level: str = Field(default="INFO")

    database_url: str = Field(...)
    db_schema: str = Field(default="orders")
    db_pool_size: int = Field(default=10, ge=1)
    db_max_overflow: int = Field(default=10, ge=0)

    jwt_secret: str = Field(...)
    jwt_algorithm: str = Field(default="HS256")

    catalog_base_url: str = Field(...)
    inventory_base_url: str = Field(...)
    internal_api_token: str | None = Field(default=None)

    http_timeout_seconds: float = Field(default=3.0, gt=0.0)
    http_max_retries: int = Field(default=2, ge=0, le=10)
    http_backoff_base_seconds: float = Field(default=0.25, ge=0.0)
    catalog_fetch_deadline_seconds: float = Field(default=10.0, gt=0.0)

    payment_failure_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    payment_timeout_seconds: float = Field(default=0.0, ge=0.0)

    order_stuck_timeout_seconds: float = Field(default=120.0, gt=0.0)
    recovery_interval_seconds: float = Field(default=15.0, gt=0.0)
    recovery_batch_size: int = Field(default=25, ge=1, le=500)
    recovery_enabled: bool = Field(default=True)

    sqs_queue_url: str = Field(...)
    sqs_endpoint_url: str | None = Field(default=None)
    aws_region: str | None = Field(default=None)

    @field_validator("jwt_secret")
    @classmethod
    def validate_jwt_secret(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("JWT_SECRET must be a non-empty string")
        return value

    @field_validator("catalog_base_url", "inventory_base_url")
    @classmethod
    def validate_http_url(cls, value: str) -> str:
        if not (value.startswith("http://") or value.startswith("https://")):
            raise ValueError("Upstream URL must start with http:// or https://")
        return value.rstrip("/")

    @field_validator("sqs_endpoint_url", mode="before")
    @classmethod
    def empty_str_to_none(cls, value: str | None) -> str | None:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @property
    def per_call_budget_seconds(self) -> float:
        backoff_total = sum(
            self.http_backoff_base_seconds * (2**attempt)
            for attempt in range(self.http_max_retries)
        )
        return (self.http_max_retries + 1) * self.http_timeout_seconds + backoff_total

    @property
    def worst_case_saga_seconds(self) -> float:
        return (
            self.catalog_fetch_deadline_seconds
            + self.per_call_budget_seconds
            + self.payment_timeout_seconds
            + 10.0
        )

    @model_validator(mode="after")
    def validate_stuck_timeout_exceeds_saga(self) -> "Settings":
        if self.order_stuck_timeout_seconds <= self.worst_case_saga_seconds:
            raise ValueError(
                f"ORDER_STUCK_TIMEOUT_SECONDS ({self.order_stuck_timeout_seconds}s) must "
                f"strictly exceed worst_case_saga_seconds ({self.worst_case_saga_seconds:.2f}s)"
            )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached service settings."""
    return Settings()
