"""The configured provider behind a hard cap on calls, for the commands that spend money: `generation-acceptance`, `thread-acceptance` and `fill-threads`."""

from dataclasses import dataclass, field
from threading import Lock

from tessera.db.guards import Refused
from tessera.lib.list_query import js_trim
from tessera.settings import Settings
from tessera.synthesis import SynthesisIdentity, SynthesisProvider, SynthesisRequest, create_synthesis_provider, synthesis_provider_identity


class CallCapReached(BaseException):  # noqa: N818
    """A BaseException on purpose: `generate_once` records any Exception as a provider_error run, and the cap is not the provider's failure."""


@dataclass
class CountedSynthesis:
    """The provider behind a hard cap on calls, also when several threads share it."""

    inner: SynthesisProvider
    max_calls: int
    calls: int = 0
    _lock: Lock = field(default_factory=Lock, repr=False)

    def complete(self, request: SynthesisRequest) -> str:
        with self._lock:
            if self.calls >= self.max_calls:
                raise CallCapReached()
            self.calls += 1
        return self.inner.complete(request)


def named_synthesis(settings: Settings, max_calls: int) -> tuple[SynthesisProvider, SynthesisIdentity, dict]:
    """The configured provider, who it is, and what it adds to each request body (the Mock sends no body).
    Refuses a Mock that nobody named, and a negative cap."""
    if max_calls < 0:
        raise Refused("--max-calls must be 0 or more")
    identity = synthesis_provider_identity(settings)
    if identity.provider == "mock" and js_trim(settings.synthesis_provider).lower() != "mock":  # ADR-0033: never a silent fallback
        raise Refused("the synthesis provider resolves to the Mock because no key is set; set SYNTHESIS_PROVIDER=mock to mean it")
    synth = create_synthesis_provider(settings)
    return synth, identity, getattr(synth, "extra_body", {})
