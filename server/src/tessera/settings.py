"""Settings from the environment, with the variable names of `backend/.env.example` where the meaning is the same."""

import math

from pydantic import Field, ValidationInfo, field_validator, model_validator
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
    # Identity (S01-06). The JWT key verifies Clerk session tokens without a network call;
    # `azp` must be one of the authorized parties (comma separated origins).
    clerk_secret_key: str = ""
    clerk_jwt_key: str = ""
    clerk_authorized_parties: str = ""
    # The Frontend API URL, e.g. https://<instance>.clerk.accounts.dev. When set, `iss` must equal it.
    clerk_issuer: str = ""
    # Test sessions: a local public key stands in for Clerk's. Never set it beside a real Clerk key.
    test_session_public_key: str = ""
    # Embeddings (S01-11): the reference's EMBEDDING_* names and selection (`createEmbeddingProvider`).
    embedding_provider: str = ""
    gemini_api_key: str = ""
    embedding_api_key: str = ""
    embedding_model: str = ""
    embedding_api_base: str = ""
    embedding_input_style: str = ""
    # Read like the reference's `ttlFromEnv`: a finite positive number, floored, else the caller's fallback.
    search_embedding_cache_ttl_seconds: str = ""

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

    @model_validator(mode="after")
    def test_sessions_exclude_real_clerk_keys(self):
        if self.test_session_public_key.strip() and (self.clerk_secret_key.strip() or self.clerk_jwt_key.strip()):
            raise ValueError(
                "TEST_SESSION_PUBLIC_KEY is set beside CLERK_SECRET_KEY or CLERK_JWT_KEY: "
                "test sessions are never enabled with real Clerk keys"
            )
        # Clerk's verify_token skips the azp check when given no parties, so a missing value would
        # quietly accept tokens minted for any origin.
        if (self.clerk_jwt_key.strip() or self.test_session_public_key.strip()) and not self.authorized_parties:
            raise ValueError("CLERK_AUTHORIZED_PARTIES is empty: session tokens would be accepted from any origin")
        return self

    @property
    def authorized_parties(self) -> list[str]:
        return [part.strip() for part in self.clerk_authorized_parties.split(",") if part.strip()]
