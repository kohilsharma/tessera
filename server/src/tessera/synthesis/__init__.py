"""Port of `backend/src/synthesis/index.ts`: which provider answers, chosen by env (ADR-0003).

The identity (`provider` origin and `model`) is recorded on every GenerationRun and is part of its reuse key, because model
ids are not globally unique and the origin is the auditable answer to which host received the text. The Mock is never a
silent fallback when a real provider is down (ADR-0033): it is chosen only when no key is configured, or by name.
"""

from dataclasses import dataclass

from tessera.lib.list_query import JS_WHITESPACE
from tessera.synthesis.base import SynthesisProvider, SynthesisRequest
from tessera.synthesis.mock import MockSynthesisProvider
from tessera.synthesis.openai import OpenAICompatibleSynthesisProvider, url_origin

__all__ = [
    "MockSynthesisProvider", "OpenAICompatibleSynthesisProvider", "SynthesisIdentity", "SynthesisProvider", "SynthesisRequest",
    "create_synthesis_provider", "synthesis_provider_identity",
]


@dataclass(frozen=True)
class SynthesisIdentity:
    provider: str
    model: str


def _trim(value: str) -> str:
    return value.strip(JS_WHITESPACE)


def _required(name: str, value: str) -> str:
    if not _trim(value):
        raise ValueError(f"{name} is required for the selected synthesis provider")
    return _trim(value)


def _choice(settings) -> str:
    explicit = _trim(settings.synthesis_provider).lower()
    if explicit in ("mock", "openai"):
        return explicit
    if explicit:
        raise ValueError(f'SYNTHESIS_PROVIDER must be mock or openai; got "{explicit}"')
    return "openai" if _trim(settings.synthesis_api_key) else "mock"


def synthesis_provider_identity(settings) -> SynthesisIdentity:
    if _choice(settings) == "mock":
        return SynthesisIdentity("mock", "mock")
    return SynthesisIdentity(url_origin(_required("SYNTHESIS_API_BASE", settings.synthesis_api_base)), _required("SYNTHESIS_MODEL", settings.synthesis_model))


def create_synthesis_provider(settings) -> SynthesisProvider:
    if _choice(settings) == "mock":
        return MockSynthesisProvider()
    if not _trim(settings.synthesis_api_key):
        raise ValueError("SYNTHESIS_PROVIDER=openai needs SYNTHESIS_API_KEY")
    return OpenAICompatibleSynthesisProvider(
        _trim(settings.synthesis_api_key),
        _required("SYNTHESIS_MODEL", settings.synthesis_model),
        _required("SYNTHESIS_API_BASE", settings.synthesis_api_base),
        _required("SYNTHESIS_ALLOWED_ORIGIN", settings.synthesis_allowed_origin),
        _trim(settings.synthesis_thinking) == "disabled",
    )
