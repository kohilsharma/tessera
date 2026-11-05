"""Settings from the environment, with the variable names of `backend/.env.example` where the meaning is the same."""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Unlike the reference, a bad rate-limit value stops startup instead of silently using the default.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    redis_url: str
    log_level: str = "info"
    auth_rate_limit_window_ms: int = Field(60_000, gt=0)
    auth_rate_limit_max: int = Field(30, ge=0)
    generation_rate_limit_window_ms: int = Field(60_000, gt=0)
    generation_rate_limit_max: int = Field(10, ge=0)
