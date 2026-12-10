from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from typing import Annotated


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+asyncpg://parcel:parcel@localhost:5432/parcel"

    api_keys: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["dev-api-key"])

    novaposhta_api_url: str = "https://api.novaposhta.ua/v2.0/json/"
    novaposhta_api_key: str = ""
    novaposhta_batch_size: int = 100
    novaposhta_min_request_interval_seconds: float = 2.0

    ukrposhta_api_url: str = "https://www.ukrposhta.ua/status-tracking/0.0.1"
    ukrposhta_api_token: str = ""
    ukrposhta_batch_size: int = 50
    ukrposhta_min_request_interval_seconds: float = 2.0

    carrier_request_timeout_seconds: float = 20.0

    poll_interval_created_minutes: int = 60
    poll_interval_in_transit_minutes: int = 30
    poll_interval_at_office_minutes: int = 120
    poll_error_backoff_minutes: int = 15
    poll_stop_after_days: int = 60
    poller_tick_seconds: float = 30.0

    reminder_after_days: float = 3
    return_risk_after_days: float = 5
    reminder_tick_seconds: float = 300.0

    notify_statuses: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["in_transit", "at_office"])

    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_use_tls: bool = False
    smtp_start_tls: bool = False
    email_from: str = "Shop <no-reply@shop.example>"
    email_tick_seconds: float = 5.0
    email_max_attempts: int = 10

    webhook_url: str = ""
    webhook_secret: str = ""
    webhook_timeout_seconds: float = 10.0
    webhook_tick_seconds: float = 3.0
    webhook_max_backoff_seconds: int = 300
    webhook_retry_window_hours: int = 72

    @field_validator("api_keys", "notify_statuses", mode="before")
    @classmethod
    def split_csv(cls, value):
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
