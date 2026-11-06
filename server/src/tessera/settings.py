"""Settings from the environment, with the variable names of `backend/.env.example` where the meaning is the same."""

import math

from pydantic import Field, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    redis_url: str
    log_level: str = "info"
    auth_rate_limit_window_ms: int | float = Field(60_000, gt=0)
    auth_rate_limit_max: int | float = Field(30, ge=0)
    generation_rate_limit_window_ms: int | float = Field(60_000, gt=0)
    generation_rate_limit_max: int | float = Field(10, ge=0)

    @field_validator("auth_rate_limit_window_ms", "auth_rate_limit_max",
                     "generation_rate_limit_window_ms", "generation_rate_limit_max", mode="before")
    @classmethod
    def rate_limit_value(cls, value, info: ValidationInfo):
        default = cls.model_fields[info.field_name].default
        try:
            number = float(value.strip() or "0") if isinstance(value, str) else float(value)
        except (TypeError, ValueError):
            return default
        valid = number > 0 if info.field_name.endswith("window_ms") else number >= 0
        if not math.isfinite(number) or not valid:
            return default
        return int(number) if number.is_integer() else number
