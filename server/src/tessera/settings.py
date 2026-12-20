"""Settings from the environment, with the variable names of `backend/.env.example` where the meaning is the same."""

import json
import math
from typing import Annotated, Any

from pydantic import Field, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from tessera.clustering.config import embed_batch_size, recency_window_hours, similarity_threshold
from tessera.clustering.config import env_number as env_real
from tessera.generation.config import DEFAULT_SYNTHESIS_MAX_TOKENS, DEFAULT_SYNTHESIS_TIMEOUT_MS, NEAR_DUPLICATE_SIMILARITY
from tessera.graph.config import (
    EDGES_PER_ENTITY,
    ENTITY_MERGE_AUTO_SIMILARITY,
    ENTITY_MERGE_REVIEW_SIMILARITY,
    ENTITY_PROMOTION_FLOOR,
    VIEW_EDGE_CITATIONS,
    VIEW_EDGES_PER_ENTITY,
    VIEW_NODE_CAP,
    VIEW_THEME_FACETS,
    env_fraction,
    env_number,
)


SYNTHESIS_OWNED_FIELDS = frozenset({"model", "messages", "max_tokens", "temperature", "response_format"})


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    redis_url: str
    log_level: str = "info"
    heartbeat_url: str = ""
    # Error tracking (PV-14): empty means Sentry is never initialised.
    sentry_dsn: str = ""
    sentry_environment: str = "development"
    # Where Brief cover images live (ADR-0015). Unset means `uploads/` under the working directory, like the reference.
    uploads_dir: str | None = None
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
    # Read like the reference's `ttlFromEnv` and `envNumber`: validated here so a bad value stops the app at startup.
    corpus_counts_cache_ttl_seconds: str = ""
    # Synthesis (S01-15): the reference's SYNTHESIS_* names and selection (`createSynthesisProvider`). Empty keys mean the Mock.
    synthesis_provider: str = ""
    synthesis_api_key: str = ""
    synthesis_api_base: str = ""
    synthesis_allowed_origin: str = ""
    synthesis_model: str = ""
    synthesis_thinking: str = ""
    # A host's own request fields (PV-28): JSON merged into every Chat Completions body, over SYNTHESIS_THINKING's. NoDecode, so the
    # validator below sees the raw text and names the setting when it is bad.
    synthesis_extra_body: Annotated[dict[str, Any], NoDecode] = {}
    synthesis_max_tokens: int | float = DEFAULT_SYNTHESIS_MAX_TOKENS
    synthesis_timeout_ms: int | float = DEFAULT_SYNTHESIS_TIMEOUT_MS
    # Market data (S01-16): the reference's MARKET_* names and selection (`createMarketProvider`). No key means the Mock, and a
    # Mock price is labelled as one (ADR-0036). TTLs are read like `ttlFromEnv`: a finite positive number, floored, else the default.
    market_provider: str = ""
    market_api_key: str = ""
    market_api_base: str = ""
    market_quote_cache_ttl_seconds: str = ""
    market_series_cache_ttl_seconds: str = ""
    market_read_cache_ttl_seconds: str = ""
    market_read_max_tokens: int | float = 2_000
    comparable_stories_cache_ttl_seconds: str = ""
    retention_window_days: int = 7
    clustering_recency_window_hours: int | float = 168
    clustering_similarity_threshold: int | float = 0.85
    clustering_embed_batch_size: int | float = 32
    # Calibrated per embedding model with the clustering threshold (ADR-0045, PV-22): a model change moves all three.
    evidence_near_duplicate_similarity: int | float = NEAR_DUPLICATE_SIMILARITY
    search_semantic_max_distance: int | float = 0.6  # cosine distance; the default lives here, since a constant in `hybrid_search` would be an import cycle
    graph_entity_promotion_floor: int = ENTITY_PROMOTION_FLOOR
    graph_view_nodes: int = VIEW_NODE_CAP
    graph_view_edges_per_entity: int = VIEW_EDGES_PER_ENTITY
    graph_view_theme_facets: int = VIEW_THEME_FACETS
    graph_view_edge_citations: int = VIEW_EDGE_CITATIONS
    graph_edges_per_entity: int = EDGES_PER_ENTITY
    graph_entity_merge_auto_similarity: int | float = ENTITY_MERGE_AUTO_SIMILARITY
    graph_entity_merge_review_similarity: int | float = ENTITY_MERGE_REVIEW_SIMILARITY

    @field_validator("graph_entity_promotion_floor", "graph_view_nodes", "graph_view_edges_per_entity",
                     "graph_view_theme_facets", "graph_view_edge_citations", "graph_edges_per_entity", mode="before")
    @classmethod
    def graph_bound(cls, value, info: ValidationInfo):
        high = {
            "graph_entity_promotion_floor": 1000, "graph_view_nodes": 200, "graph_view_edges_per_entity": 100,
            "graph_view_theme_facets": 100, "graph_view_edge_citations": 200, "graph_edges_per_entity": 500,
        }[info.field_name]
        return env_number(info.field_name.upper(), value, cls.model_fields[info.field_name].default, low=1, high=high)

    @field_validator("graph_entity_merge_auto_similarity", "graph_entity_merge_review_similarity", mode="before")
    @classmethod
    def merge_similarity(cls, value, info: ValidationInfo):
        return env_fraction(info.field_name.upper(), value, cls.model_fields[info.field_name].default)

    @field_validator("synthesis_extra_body", mode="before")
    @classmethod
    def extra_body(cls, value):
        if isinstance(value, str):
            try:
                value = json.loads(value) if value.strip() else {}
            except json.JSONDecodeError as problem:
                raise ValueError(f"SYNTHESIS_EXTRA_BODY must be a JSON object: {problem}") from None
        if not isinstance(value, dict):
            raise ValueError(f"SYNTHESIS_EXTRA_BODY must be a JSON object, not {type(value).__name__}")
        if reserved := sorted(value.keys() & SYNTHESIS_OWNED_FIELDS):
            raise ValueError(f"SYNTHESIS_EXTRA_BODY may not set {', '.join(reserved)}: the request owns them")
        return value

    @field_validator("retention_window_days", mode="before")
    @classmethod
    def retention_window(cls, value, info: ValidationInfo):
        return env_number(info.field_name.upper(), value, cls.model_fields[info.field_name].default, low=1, high=365)

    @model_validator(mode="after")
    def review_band_is_below_the_automatic_bar(self):
        if self.graph_entity_merge_review_similarity >= self.graph_entity_merge_auto_similarity:
            raise ValueError(
                f"GRAPH_ENTITY_MERGE_REVIEW_SIMILARITY ({self.graph_entity_merge_review_similarity}) must be below "
                f"GRAPH_ENTITY_MERGE_AUTO_SIMILARITY ({self.graph_entity_merge_auto_similarity}), or nothing is ever reviewed."
            )
        return self

    @field_validator("clustering_recency_window_hours", mode="before")
    @classmethod
    def recency_window(cls, value):
        return recency_window_hours(str(value))

    @field_validator("clustering_similarity_threshold", mode="before")
    @classmethod
    def similarity(cls, value):
        return similarity_threshold(str(value))

    @field_validator("evidence_near_duplicate_similarity", "search_semantic_max_distance", mode="before")
    @classmethod
    def embedding_knob(cls, value, info: ValidationInfo):
        high = 2 if info.field_name == "search_semantic_max_distance" else 1  # cosine distance spans 0 to 2
        return env_real(info.field_name.upper(), value, cls.model_fields[info.field_name].default, low=0, high=high)

    @field_validator("clustering_embed_batch_size", mode="before")
    @classmethod
    def embed_batch(cls, value):
        return embed_batch_size(str(value))

    @field_validator("synthesis_max_tokens", "synthesis_timeout_ms", "market_read_max_tokens", mode="before")
    @classmethod
    def synthesis_budget(cls, value, info: ValidationInfo):
        # The reference does `Number(env ?? default)`, so an empty or malformed value would silently become 0 or NaN and make
        # every call fail. Here an unset, empty, malformed or non-positive value is the default.
        default = cls.model_fields[info.field_name].default
        try:
            number = float(value.strip() or "0") if isinstance(value, str) else float(value)
        except (TypeError, ValueError):
            return default
        if not (math.isfinite(number) and number > 0):
            return default
        return int(number) if number.is_integer() else number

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
