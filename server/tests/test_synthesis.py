"""The synthesis transport, the OpenAI-compatible adapter and provider selection (S01-15, #134). No database, no network.

`post_json_with_retry` is held to the reference's `postJsonWithRetry` (`backend/src/lib/openaiCompatible.ts`): 5 attempts, the
statuses it retries, `Retry-After` first and a jittered exponential backoff second, and one deadline over the whole call.
Origins are held to `new URL(...).origin` through `fixtures/ts_generation.json`.
"""

import json
from pathlib import Path

import httpx
import pytest

from tessera.lib import openai_compatible
from tessera.lib.openai_compatible import MAX_ATTEMPTS, RETRYABLE, post_json_with_retry
from tessera.settings import Settings
from tessera.synthesis import (
    MockSynthesisProvider,
    OpenAICompatibleSynthesisProvider,
    SynthesisRequest,
    create_synthesis_provider,
    synthesis_provider_identity,
)
from tessera.synthesis.openai import url_origin

TS = json.loads((Path(__file__).parent / "fixtures" / "ts_generation.json").read_text())
URL = "https://api.example.com/v1/chat/completions"


class Server:
    """A transport answering from a script of (status, headers, body); the last entry repeats."""

    def __init__(self, *script) -> None:
        self.script, self.requests = list(script), []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        status, headers, body = self.script[min(len(self.requests), len(self.script)) - 1]
        return httpx.Response(status, headers=headers, content=body if isinstance(body, bytes) else json.dumps(body).encode())

    @property
    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))


@pytest.fixture
def sleeps(monkeypatch):
    slept = []
    monkeypatch.setattr(openai_compatible.time, "sleep", slept.append)
    return slept


def ok(body=None):
    return (200, {}, body if body is not None else {"ok": True})


def test_the_retryable_statuses_are_the_references():
    assert RETRYABLE == {408, 409, 429, 500, 502, 503, 504} and MAX_ATTEMPTS == 5


@pytest.mark.parametrize("status", sorted(RETRYABLE))
def test_a_retryable_status_is_retried_and_the_next_answer_returned(status, sleeps):
    server = Server((status, {}, b"busy"), ok({"answer": 1}))
    assert post_json_with_retry(server.client, URL, "key", {"q": 1}, "synthesis") == {"answer": 1}
    assert len(server.requests) == 2 and len(sleeps) == 1


@pytest.mark.parametrize("status", [400, 401, 403, 404, 422, 301, 302, 418])
def test_any_other_failure_is_not_retried(status, sleeps):
    server = Server((status, {}, b"no"))
    with pytest.raises(RuntimeError, match=f"synthesis request failed: {status} no"):
        post_json_with_retry(server.client, URL, "key", {}, "synthesis")
    assert len(server.requests) == 1 and sleeps == []


def test_five_attempts_then_the_last_status_and_body_are_reported(sleeps):
    server = Server((503, {}, b"first"), (503, {}, b"second"), (503, {}, b"third"), (503, {}, b"fourth"), (502, {}, b"fifth"))
    with pytest.raises(RuntimeError, match="synthesis request failed: 502 fifth"):
        post_json_with_retry(server.client, URL, "key", {}, "synthesis")
    assert len(server.requests) == 5 and len(sleeps) == 4


def test_the_backoff_is_exponential_with_under_250ms_of_jitter(sleeps):
    server = Server((500, {}, b"x"))
    with pytest.raises(RuntimeError):
        post_json_with_retry(server.client, URL, "key", {}, "synthesis")
    for attempt, delay in enumerate(sleeps):
        assert (2**attempt * 500) / 1000 <= delay < (2**attempt * 500 + 250) / 1000


def test_retry_after_is_honoured_in_seconds_and_a_bad_value_falls_back_to_the_backoff(sleeps):
    server = Server((429, {"retry-after": "7"}, b"slow down"), (429, {"retry-after": "soon"}, b""), (429, {"retry-after": "-3"}, b""), (429, {"retry-after": "0"}, b""), ok())
    post_json_with_retry(server.client, URL, "key", {}, "synthesis")
    assert sleeps[0] == 7 and all(0.5 <= d < 4.25 for d in sleeps[1:])


def test_the_request_carries_the_key_the_body_and_never_follows_a_redirect(sleeps):
    server = Server(ok())
    post_json_with_retry(server.client, URL, "sk-secret", {"model": "m"}, "synthesis")
    [request] = server.requests
    assert request.headers["authorization"] == "Bearer sk-secret" and json.loads(request.content) == {"model": "m"}


def test_the_deadline_cuts_a_long_retry_after_and_stops_retrying(sleeps, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(openai_compatible.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(openai_compatible.time, "sleep", lambda s: (sleeps.append(s), clock.__setitem__(0, clock[0] + s)))
    server = Server((429, {"retry-after": "120"}, b"wait two minutes"))
    with pytest.raises(RuntimeError, match="synthesis request failed: 429 wait two minutes"):
        post_json_with_retry(server.client, URL, "key", {}, "synthesis", deadline=101.0)
    assert sleeps == [1.0] and len(server.requests) == 1


def test_a_deadline_that_has_already_passed_never_reaches_the_host():
    server = Server(ok())
    with pytest.raises(httpx.TimeoutException):
        post_json_with_retry(server.client, URL, "key", {}, "synthesis", deadline=-1.0)
    assert server.requests == []


def test_each_attempt_gets_the_time_that_remains(monkeypatch, sleeps):
    seen = []
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"ok": 1})))
    real_post = client.post
    client.post = lambda *a, **kw: (seen.append(kw.get("timeout")), real_post(*a, **kw))[1]
    monkeypatch.setattr(openai_compatible.time, "monotonic", lambda: 10.0)
    post_json_with_retry(client, URL, "key", {}, "synthesis", deadline=12.5)
    assert seen == [2.5]
    post_json_with_retry(client, URL, "key", {}, "embeddings")  # no deadline: the client's own timeout applies
    assert seen[-1] is None


# --- the adapter ------------------------------------------------------------------------------------------------------------------

def provider(server, **kw):
    return OpenAICompatibleSynthesisProvider("sk-secret", "model-x", "https://api.example.com/v1/", "https://api.example.com", client=server.client, **kw)


def completion(content="hello"):
    return (200, {}, {"choices": [{"message": {"content": content}}]})


def test_the_request_body_is_the_references(sleeps):
    server = Server(completion('{"claims": []}'))
    answer = provider(server).complete(SynthesisRequest(prompt="the prompt", system="the system", json=True, max_tokens=4000, task="synthesis"))
    assert answer == '{"claims": []}'
    [request] = server.requests
    assert str(request.url) == "https://api.example.com/v1/chat/completions"
    assert json.loads(request.content) == {
        "model": "model-x", "temperature": 0.2, "max_tokens": 4000, "response_format": {"type": "json_object"},
        "messages": [{"role": "system", "content": "the system"}, {"role": "user", "content": "the prompt"}],
    }


def test_defaults_and_optional_fields(sleeps):
    server = Server(completion(), completion())
    provider(server).complete(SynthesisRequest(prompt="p"))
    provider(server, extra_body={"thinking": {"type": "disabled"}}).complete(SynthesisRequest(prompt="p", json=True, temperature=0))
    first, second = (json.loads(r.content) for r in server.requests)
    assert first == {"model": "model-x", "temperature": 0.2, "max_tokens": 2000, "messages": [{"role": "user", "content": "p"}]}
    assert second["temperature"] == 0 and second["thinking"] == {"type": "disabled"} and second["response_format"] == {"type": "json_object"}


@pytest.mark.parametrize("body", [{}, {"choices": []}, {"choices": [{}]}, {"choices": [{"message": {}}]}, {"choices": [{"message": {"content": ""}}]},
                                  {"choices": "x"}, {"choices": [None]}, {"choices": [{"message": {"content": None}}]}, [], "text"])
def test_an_answer_with_no_content_is_an_error(body):
    with pytest.raises(RuntimeError, match="model-x returned no completion content"):
        provider(Server((200, {}, body))).complete(SynthesisRequest(prompt="p"))


def test_the_request_deadline_comes_from_its_timeout(monkeypatch):
    seen = []
    monkeypatch.setattr("tessera.synthesis.openai.post_json_with_retry", lambda *a, **_: seen.append(a[-1]) or {"choices": [{"message": {"content": "x"}}]})
    monkeypatch.setattr("tessera.synthesis.openai.time.monotonic", lambda: 50.0)
    provider(Server(ok())).complete(SynthesisRequest(prompt="p", timeout_ms=2500))
    provider(Server(ok())).complete(SynthesisRequest(prompt="p"))
    assert seen == [52.5, None]


@pytest.mark.parametrize("api_base,allowed", [
    ("http://api.example.com/v1", "http://api.example.com"),  # plain http is never approved
    ("https://api.example.com/v1", "https://other.example.com"),
    ("https://api.example.com:8443/v1", "https://api.example.com"),
    ("https://evil.example.com/v1", "https://api.example.com"),
    ("https://api.example.com.evil.example/v1", "https://api.example.com"),
])
def test_the_endpoint_must_be_https_on_the_approved_origin(api_base, allowed):
    with pytest.raises(ValueError, match="SYNTHESIS_API_BASE must use the approved origin"):
        OpenAICompatibleSynthesisProvider("k", "m", api_base, allowed)


@pytest.mark.parametrize("fixture", TS["origins"], ids=lambda c: repr(c["input"]))
def test_origins_equal_nodes_or_are_refused_never_spelled_differently(fixture):
    try:
        got = url_origin(fixture["input"])
    except ValueError:
        got = "ERR"
    assert got == fixture["origin"] or got == "ERR"


def test_the_origins_an_api_base_really_takes_equal_nodes():
    real = {c["input"]: c["origin"] for c in TS["origins"]}
    for url in ("https://api.deepseek.com", "https://API.DeepSeek.com:443/v1/", "https://api.deepseek.com:8443", "http://x.example:80", "HTTPS://Host.Example",
                "https://host.example:00443", "https://1.2.3.4:443", "https://user:pw@host.example/", " https://pad.example ", "https://a_b.example/", "https://host.example./"):
        assert url_origin(url) == real[url], url


# --- provider selection (ADR-0003, ADR-0033) -------------------------------------------------------------------------------------------

def settings(**kw):
    return Settings(database_url="postgresql://x", redis_url="redis://x", _env_file=None, **kw)


REAL = dict(synthesis_api_key="sk", synthesis_api_base="https://API.example.com:443/v1", synthesis_allowed_origin="https://api.example.com", synthesis_model="m1")


def test_no_key_and_no_name_is_the_mock_with_the_identity_mock_mock():
    s = settings()
    assert isinstance(create_synthesis_provider(s), MockSynthesisProvider)
    assert synthesis_provider_identity(s).__dict__ == {"provider": "mock", "model": "mock"}


def test_a_key_selects_the_real_provider_and_records_its_origin_and_model():
    s = settings(**REAL)
    assert isinstance(create_synthesis_provider(s), OpenAICompatibleSynthesisProvider)
    assert synthesis_provider_identity(s).__dict__ == {"provider": "https://api.example.com", "model": "m1"}


@pytest.mark.parametrize("name", ["mock", " MOCK ", "Mock\n"])
def test_the_mock_can_be_chosen_by_name_even_with_a_key(name):
    s = settings(synthesis_provider=name, **REAL)
    assert isinstance(create_synthesis_provider(s), MockSynthesisProvider) and synthesis_provider_identity(s).provider == "mock"


def test_an_unknown_provider_name_is_refused_with_the_references_message():
    with pytest.raises(ValueError, match='SYNTHESIS_PROVIDER must be mock or openai; got "gemini"'):
        create_synthesis_provider(settings(synthesis_provider=" Gemini "))


def test_openai_without_a_key_is_refused_and_never_falls_back_to_the_mock():
    with pytest.raises(ValueError, match="SYNTHESIS_PROVIDER=openai needs SYNTHESIS_API_KEY"):
        create_synthesis_provider(settings(synthesis_provider="openai", **{**REAL, "synthesis_api_key": ""}))


@pytest.mark.parametrize("missing", ["synthesis_api_base", "synthesis_model", "synthesis_allowed_origin"])
def test_a_real_provider_needs_its_base_model_and_origin(missing):
    with pytest.raises(ValueError, match=f"{missing.upper()} is required for the selected synthesis provider"):
        create_synthesis_provider(settings(**{**REAL, missing: "  "}))


def test_thinking_is_disabled_only_when_asked():
    assert create_synthesis_provider(settings(synthesis_thinking=" disabled ", **REAL)).extra_body == {"thinking": {"type": "disabled"}}
    assert create_synthesis_provider(settings(synthesis_thinking="enabled", **REAL)).extra_body == {}


@pytest.mark.parametrize("raw,expected", [("", 4000), ("0", 4000), ("-5", 4000), ("abc", 4000), ("nan", 4000), ("inf", 4000), ("1500", 1500), (" 2500.5 ", 2500.5)])
def test_the_token_budget_falls_back_when_unset_or_unusable(raw, expected):
    assert settings(synthesis_max_tokens=raw).synthesis_max_tokens == expected


@pytest.mark.parametrize("raw,expected", [("", 180_000), ("0", 180_000), ("x", 180_000), ("60000", 60_000)])
def test_the_time_budget_falls_back_when_unset_or_unusable(raw, expected):
    assert settings(synthesis_timeout_ms=raw).synthesis_timeout_ms == expected


# --- SYNTHESIS_EXTRA_BODY: a host's own request fields, merged into every body (PV-28, #229) ------------------------------------

GEMMA = {"chat_template_kwargs": {"enable_thinking": False}}


def test_the_extra_body_is_read_from_the_environment_as_json(monkeypatch):
    monkeypatch.setenv("SYNTHESIS_EXTRA_BODY", json.dumps(GEMMA))
    assert settings().synthesis_extra_body == GEMMA
    monkeypatch.setenv("SYNTHESIS_EXTRA_BODY", "  ")
    assert settings().synthesis_extra_body == {}


@pytest.mark.parametrize("raw,problem", [
    ("{not json", "must be a JSON object"), ("[1]", "must be a JSON object"), ('"text"', "must be a JSON object"), ("null", "must be a JSON object"),
    ('{"model": "other"}', "may not set model"), ('{"max_tokens": 9000, "messages": []}', "may not set max_tokens, messages"),
    ('{"temperature": 1}', "may not set temperature"), ('{"response_format": null}', "may not set response_format"),
])
def test_a_bad_extra_body_fails_startup_naming_the_setting(monkeypatch, raw, problem):
    monkeypatch.setenv("SYNTHESIS_EXTRA_BODY", raw)
    with pytest.raises(ValueError, match=f"SYNTHESIS_EXTRA_BODY {problem}"):
        settings()


def test_the_extra_body_reaches_the_posted_json(sleeps):
    server = Server(completion())
    create = create_synthesis_provider(settings(synthesis_extra_body=json.dumps(GEMMA), **REAL))
    create.client = server.client
    create.complete(SynthesisRequest(prompt="p", json=True, max_tokens=200))
    body = json.loads(server.requests[0].content)
    assert body["chat_template_kwargs"] == {"enable_thinking": False} and body["max_tokens"] == 200 and "thinking" not in body


def test_an_owned_field_in_an_extra_body_built_past_settings_does_not_override_the_request(sleeps):
    server = Server(completion())
    provider(server, extra_body={"max_tokens": 1, "model": "other", "top_k": 5}).complete(SynthesisRequest(prompt="p", max_tokens=200))
    body = json.loads(server.requests[0].content)
    assert (body["max_tokens"], body["model"], body["top_k"]) == (200, "model-x", 5)


def test_thinking_disabled_alone_still_sends_deepseeks_field_and_the_extra_body_wins_a_shared_key(sleeps):
    server = Server(completion())
    deepseek = create_synthesis_provider(settings(synthesis_thinking="disabled", **REAL))
    deepseek.client = server.client
    deepseek.complete(SynthesisRequest(prompt="p"))
    assert json.loads(server.requests[0].content)["thinking"] == {"type": "disabled"}
    assert create_synthesis_provider(settings(synthesis_thinking="disabled", **REAL)).extra_body == {"thinking": {"type": "disabled"}}
    both = settings(synthesis_thinking="disabled", synthesis_extra_body='{"thinking": {"type": "enabled"}, "top_k": 5}', **REAL)
    assert create_synthesis_provider(both).extra_body == {"thinking": {"type": "enabled"}, "top_k": 5}
