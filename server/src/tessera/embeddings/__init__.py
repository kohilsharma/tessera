"""Ports of `backend/src/embeddings/*`: the 1024-dim provider interface, its Mock and two hosted adapters (ADR-0017, 0023, 0025).

Stored vectors are used as they are; nothing here re-embeds. The Mock reproduces the TS Mock's floats exactly,
so a Mock-embedded clone answers the same on both stacks.
"""

import logging
import math
from collections.abc import Iterable
from typing import Literal, Protocol

import httpx

from tessera.lib.openai_compatible import post_json_with_retry
from tessera.settings import Settings

EMBEDDING_DIMENSIONS = 1024
EmbeddingKind = Literal["query", "passage"]
# `plain` sends the text unchanged (bge-m3). `instruct` sends passages unchanged and wraps a query in the task line the
# Qwen3-Embedding model card gives: `def get_detailed_instruct(task_description, query): return f'Instruct: {task_description}\nQuery:{query}'`
# (no space after `Query:`). The task line is the card's with "web search query / passages" put in news terms.
INPUT_STYLES = ("prefix", "input_type", "plain", "instruct")
INSTRUCT_TASK = "Given a news search query, retrieve relevant news articles"
MASK = 0xFFFFFFFF
TIMEOUT = httpx.Timeout(30.0)


class WrongDimensions(RuntimeError):
    """A host returned a vector that is not 1024 wide. Distinct from a failed request: nothing can be stored from this model."""


class EmbeddingProvider(Protocol):
    def embed(self, text: str, kind: EmbeddingKind = "passage") -> list[float]: ...
    def embed_batch(self, texts: list[str], kind: EmbeddingKind = "passage") -> list[list[float]]: ...


def embedding_model_id(provider: EmbeddingProvider) -> str:
    """What a stored vector records as its maker (`embeddingModel`): the hosted model's id, `mock` for the Mock (it has none)."""
    return getattr(provider, "model", None) or "mock"


# Workers AI refuses bge-m3 input past 8,192 tokens (error 8007, PV-22). PV-21 measured this cut; characters / 4 keeps Latin-script
# text under the limit, but denser scripts could still pass it.
EMBEDDING_MAX_CHARS = 24_000


def embedding_text(title: str, analysis_text: str | None) -> str:
    """The one text an Article is embedded from: clustering, the seed, `tessera re-embed` and the bench all read it."""
    return f"{title}\n{analysis_text or ''}"[:EMBEDDING_MAX_CHARS]


def to_vector_literal(vector: Iterable[float]) -> str:
    """pgvector's text input. Python's float repr differs from JavaScript's (`1.0`, `1e-07`); pgvector reads both the same."""
    return "[" + ",".join(repr(x) for x in vector) + "]"


def _hash_string(text: str) -> int:
    """FNV-1a over UTF-16 code units (`charCodeAt`), with `Math.imul` as a masked multiply."""
    data = text.encode("utf-16-le", "surrogatepass")
    h = 0x811C9DC5
    for i in range(0, len(data), 2):
        h ^= data[i] | (data[i + 1] << 8)
        h = (h * 0x01000193) & MASK
    return h


def _next_uint32(seed: int) -> int:
    seed = (seed ^ (seed << 13)) & MASK
    seed ^= seed >> 17
    return (seed ^ (seed << 5)) & MASK


def _normalize(vector: list[float]) -> list[float]:
    total = 0.0
    for x in vector:  # left to right like `reduce`: Python 3.12+ `sum()` compensates and would round differently
        total += x * x
    magnitude = math.sqrt(total) or 1
    return [x / magnitude for x in vector]


class MockEmbeddingProvider:
    """ADR-0003's Mock: the same text always gives the same unit vector. The kind is ignored, as in the reference."""

    def embed(self, text: str, kind: EmbeddingKind = "passage") -> list[float]:
        seed = _hash_string(text) or 1  # xorshift32 is fixed at 0 for seed 0
        vector = []
        for _ in range(EMBEDDING_DIMENSIONS):
            seed = _next_uint32(seed)
            vector.append((seed / 0xFFFFFFFF) * 2 - 1)
        return _normalize(vector)

    def embed_batch(self, texts: list[str], kind: EmbeddingKind = "passage") -> list[list[float]]:
        return [self.embed(text, kind) for text in texts]


class GeminiEmbeddingProvider:
    DEFAULT_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(self, api_key: str, model: str, api_base: str = "", client: httpx.Client | None = None) -> None:
        self.api_key, self.model = api_key, model
        self.api_base = api_base or self.DEFAULT_API_BASE
        self.client = client or httpx.Client(timeout=TIMEOUT)

    def embed(self, text: str, kind: EmbeddingKind = "passage") -> list[float]:
        return self.embed_batch([text], kind)[0]

    def embed_batch(self, texts: list[str], kind: EmbeddingKind = "passage") -> list[list[float]]:
        if not texts:
            return []
        try:
            res = self.client.post(
                f"{self.api_base.removesuffix('/')}/{self.model}:batchEmbedContents",
                follow_redirects=True,
                headers={"x-goog-api-key": self.api_key},
                json={
                    "requests": [
                        {
                            "model": f"models/{self.model}",
                            "content": {"parts": [{"text": text}]},
                            "taskType": "RETRIEVAL_QUERY" if kind == "query" else "RETRIEVAL_DOCUMENT",
                            "outputDimensionality": EMBEDDING_DIMENSIONS,
                        }
                        for text in texts
                    ]
                },
            )
        except httpx.TransportError as error:
            from tessera.jobs import mark_provider_outcome_unknown
            mark_provider_outcome_unknown(error)
            raise
        if not res.is_success:
            raise RuntimeError(f"Gemini embedding request failed: {res.status_code} {res.text}")
        rows = res.json().get("embeddings") or []
        if len(rows) != len(texts):
            raise RuntimeError(f"Gemini returned {len(rows)} vectors for {len(texts)} inputs")
        out = []
        for row in rows:
            values = row.get("values") or []
            if len(values) != EMBEDDING_DIMENSIONS:
                raise RuntimeError(f"Gemini returned {len(values)} dimensions, expected {EMBEDDING_DIMENSIONS} (ADR-0017)")
            out.append(values)
        return out


class OpenAIEmbeddingProvider:
    def __init__(self, api_key: str, model: str, api_base: str, input_style: str = "prefix", client: httpx.Client | None = None,
                 exact_dimensions: bool = False) -> None:
        self.api_key, self.model, self.api_base, self.input_style = api_key, model, api_base, input_style
        self.client = client or httpx.Client(timeout=TIMEOUT)
        # The app truncates a wider vector (a Matryoshka model); the embedding bench must not, or it would compare cut-down vectors.
        self.exact_dimensions = exact_dimensions

    def _inputs(self, texts: list[str], kind: EmbeddingKind) -> list[str]:
        if self.input_style == "prefix":
            return [f"{kind}: {t}" for t in texts]
        if self.input_style == "instruct" and kind == "query":
            return [f"Instruct: {INSTRUCT_TASK}\nQuery:{t}" for t in texts]
        return texts

    def embed(self, text: str, kind: EmbeddingKind = "passage") -> list[float]:
        return self.embed_batch([text], kind)[0]

    def embed_batch(self, texts: list[str], kind: EmbeddingKind = "passage") -> list[list[float]]:
        if not texts:
            return []
        body: dict = {"model": self.model, "input": self._inputs(texts, kind)}
        if self.input_style == "input_type":
            body["input_type"] = kind
        parsed = post_json_with_retry(self.client, f"{self.api_base.removesuffix('/')}/embeddings", self.api_key, body, "embeddings")
        rows = parsed.get("data") or []
        if len(rows) != len(texts):
            raise RuntimeError(f"embedding batch returned {len(rows)} vectors for {len(texts)} inputs")
        out: list[list[float]] = [[] for _ in texts]
        for position, row in enumerate(rows):
            index = row.get("index")
            out[position if index is None else index] = self._stored(row.get("embedding") or [])
        return out

    def _stored(self, values: list[float]) -> list[float]:
        if self.exact_dimensions and len(values) != EMBEDDING_DIMENSIONS:
            raise WrongDimensions(f"{self.model} returned {len(values)} dimensions, need exactly {EMBEDDING_DIMENSIONS} (ADR-0017)")
        if len(values) < EMBEDDING_DIMENSIONS:
            raise WrongDimensions(f"{self.model} returned {len(values)} dimensions, need at least {EMBEDDING_DIMENSIONS} (ADR-0017)")
        return _normalize([float(v) for v in values[:EMBEDDING_DIMENSIONS]])


def _required(value: str, key: str) -> str:
    if not value.strip():
        raise ValueError(f"{key} is required for the selected embedding provider")
    return value.strip()


def create_embedding_provider(settings: Settings) -> EmbeddingProvider:
    """`createEmbeddingProvider()`: an explicit EMBEDDING_PROVIDER, else Gemini's key, else an OpenAI-compatible key, else the Mock."""
    gemini_key = settings.gemini_api_key.strip()
    openai_key = settings.embedding_api_key.strip()
    explicit = settings.embedding_provider.strip().lower()
    if explicit and explicit not in ("mock", "openai", "gemini"):
        raise ValueError(f'EMBEDDING_PROVIDER must be mock, openai, or gemini; got "{explicit}"')
    choice = explicit or ("gemini" if gemini_key else "openai" if openai_key else "mock")

    if choice == "mock":
        if not explicit:
            logging.getLogger("tessera").warning("[embeddings] no embedding key set — using the Mock provider; semantic results are placeholders.")
        return MockEmbeddingProvider()
    if choice == "gemini":
        if not gemini_key:
            raise ValueError("EMBEDDING_PROVIDER=gemini needs GEMINI_API_KEY")
        return GeminiEmbeddingProvider(gemini_key, _required(settings.embedding_model, "EMBEDDING_MODEL"), settings.embedding_api_base.strip())
    if not openai_key:
        raise ValueError("EMBEDDING_PROVIDER=openai needs EMBEDDING_API_KEY")
    style = settings.embedding_input_style.strip() or "prefix"
    model = _required(settings.embedding_model, "EMBEDDING_MODEL")
    base = _required(settings.embedding_api_base, "EMBEDDING_API_BASE")
    if style not in INPUT_STYLES:
        raise ValueError(f'EMBEDDING_INPUT_STYLE must be {", ".join(INPUT_STYLES[:-1])}, or {INPUT_STYLES[-1]}; got "{style}"')
    return OpenAIEmbeddingProvider(openai_key, model, base, style)
