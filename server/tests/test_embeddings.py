"""Embedding adapters (S01-11, #130): ports of `backend/src/embeddings/*` and their tests.

`fixtures/ts_mock_vectors.json` was written by running the TS `MockEmbeddingProvider` (via `npx tsx` in
`backend/`) over the inputs it keys; the Python Mock must give the same floats, bit for bit.
"""

import json
import math
from pathlib import Path

import httpx
import pytest

from tessera.embeddings import (
    EMBEDDING_DIMENSIONS,
    GeminiEmbeddingProvider,
    MockEmbeddingProvider,
    OpenAIEmbeddingProvider,
    WrongDimensions,
    create_embedding_provider,
    embedding_text,
)
from tessera.settings import Settings

TS_VECTORS = json.loads((Path(__file__).parent / "fixtures" / "ts_mock_vectors.json").read_text())


@pytest.mark.parametrize("provider", ["openai", "gemini"])
def test_an_embedding_timeout_is_raised_once_and_leaves_the_outcome_known(provider):
    from tessera.jobs import _UNKNOWN_PROVIDER

    calls = []

    def timeout(request):
        calls.append(request)
        raise httpx.ReadTimeout("response never arrived")

    token = _UNKNOWN_PROVIDER.set(False)
    try:
        with httpx.Client(transport=httpx.MockTransport(timeout)) as client:
            embedder = (GeminiEmbeddingProvider("fake", "model", client=client) if provider == "gemini"
                        else OpenAIEmbeddingProvider("fake", "model", "https://provider.example/v1", client=client))
            with pytest.raises(httpx.ReadTimeout):
                embedder.embed_batch(["reporting"])
        assert not _UNKNOWN_PROVIDER.get() and len(calls) == 1
    finally:
        _UNKNOWN_PROVIDER.reset(token)


@pytest.mark.parametrize("text", list(TS_VECTORS))
def test_the_mock_gives_the_ts_mocks_vector_for_the_same_text(text):
    assert MockEmbeddingProvider().embed(text) == TS_VECTORS[text]


def test_the_mock_ignores_the_kind_and_batches_one_text_at_a_time():
    mock = MockEmbeddingProvider()
    assert mock.embed("x", "query") == mock.embed("x", "passage")
    assert mock.embed_batch(["a", "b"]) == [mock.embed("a"), mock.embed("b")]


def test_the_mock_is_a_unit_vector_of_the_fixed_width():
    vector = MockEmbeddingProvider().embed("any headline")
    assert len(vector) == EMBEDDING_DIMENSIONS
    assert math.isclose(math.sqrt(sum(x * x for x in vector)), 1, abs_tol=1e-5)


# --- selection ---------------------------------------------------------------------------------

def settings(**values) -> Settings:
    return Settings(database_url="postgresql://x/y", redis_url="redis://x", _env_file=None, **values)  # type: ignore[call-arg]


def test_selection_falls_back_to_the_mock_without_a_key():
    assert isinstance(create_embedding_provider(settings()), MockEmbeddingProvider)


def test_selection_uses_gemini_once_its_key_and_model_are_set():
    assert isinstance(create_embedding_provider(settings(gemini_api_key="k", embedding_model="m")), GeminiEmbeddingProvider)


def test_selection_prefers_gemini_over_an_openai_key_and_honours_an_explicit_choice():
    both = {"gemini_api_key": "g", "embedding_api_key": "o", "embedding_model": "m", "embedding_api_base": "https://h/v1"}
    assert isinstance(create_embedding_provider(settings(**both)), GeminiEmbeddingProvider)
    assert isinstance(create_embedding_provider(settings(**both, embedding_provider=" OpenAI ")), OpenAIEmbeddingProvider)
    assert isinstance(create_embedding_provider(settings(**both, embedding_provider="mock")), MockEmbeddingProvider)


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"embedding_provider": "cohere"}, 'EMBEDDING_PROVIDER must be mock, openai, or gemini; got "cohere"'),
        ({"embedding_provider": "gemini"}, "EMBEDDING_PROVIDER=gemini needs GEMINI_API_KEY"),
        ({"gemini_api_key": "k"}, "EMBEDDING_MODEL is required for the selected embedding provider"),
        ({"embedding_provider": "openai"}, "EMBEDDING_PROVIDER=openai needs EMBEDDING_API_KEY"),
        ({"embedding_api_key": "k", "embedding_model": "m"}, "EMBEDDING_API_BASE is required for the selected embedding provider"),
        (
            {"embedding_api_key": "k", "embedding_model": "m", "embedding_api_base": "b", "embedding_input_style": "suffix"},
            'EMBEDDING_INPUT_STYLE must be prefix, input_type, plain, or instruct; got "suffix"',
        ),
    ],
)
def test_selection_errors_are_the_references(values, message):
    with pytest.raises(ValueError) as error:
        create_embedding_provider(settings(**values))
    assert str(error.value) == message


# --- hosted adapters (no network: an httpx mock transport) --------------------------------------

VALUES = [i / EMBEDDING_DIMENSIONS for i in range(EMBEDDING_DIMENSIONS)]


def recording(responses):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return responses.pop(0)

    return calls, httpx.Client(transport=httpx.MockTransport(handler))


def test_gemini_uses_batch_embed_contents_with_the_document_task_type():
    calls, client = recording([httpx.Response(200, json={"embeddings": [{"values": VALUES}]})])
    assert GeminiEmbeddingProvider("test-key", "gemini-test-model", client=client).embed("hello world") == VALUES
    [request] = calls
    assert str(request.url) == "https://generativelanguage.googleapis.com/v1beta/models/gemini-test-model:batchEmbedContents"
    assert request.headers["x-goog-api-key"] == "test-key"
    assert json.loads(request.content)["requests"] == [
        {
            "model": "models/gemini-test-model",
            "content": {"parts": [{"text": "hello world"}]},
            "taskType": "RETRIEVAL_DOCUMENT",
            "outputDimensionality": EMBEDDING_DIMENSIONS,
        }
    ]


def test_gemini_marks_a_query_and_refuses_the_wrong_width_or_a_failed_response():
    calls, client = recording([httpx.Response(200, json={"embeddings": [{"values": VALUES}]})])
    GeminiEmbeddingProvider("k", "m", client=client).embed("terms", "query")
    assert json.loads(calls[0].content)["requests"][0]["taskType"] == "RETRIEVAL_QUERY"

    _, client = recording([httpx.Response(200, json={"embeddings": [{"values": [1, 2, 3]}]})])
    with pytest.raises(RuntimeError, match=f"3 dimensions, expected {EMBEDDING_DIMENSIONS}"):
        GeminiEmbeddingProvider("k", "m", client=client).embed("hello")

    _, client = recording([httpx.Response(429, text="rate limited")])
    with pytest.raises(RuntimeError, match="429 rate limited"):
        GeminiEmbeddingProvider("k", "m", client=client).embed("hello")


def test_gemini_follows_a_same_origin_redirect_without_changing_the_request():
    calls, client = recording([
        httpx.Response(307, headers={"location": "/redirected"}),
        httpx.Response(200, json={"embeddings": [{"values": VALUES}]}),
    ])
    assert GeminiEmbeddingProvider("test-key", "m", client=client).embed("hello", "query") == VALUES
    assert len(calls) == 2 and calls[1].url.path == "/redirected"
    assert calls[1].method == "POST" and calls[1].content == calls[0].content
    assert calls[1].headers["x-goog-api-key"] == "test-key"


def test_openai_prefixes_the_kind_truncates_and_renormalizes_in_index_order():
    long = [3.0, 4.0] + [0.0] * EMBEDDING_DIMENSIONS
    calls, client = recording([
        httpx.Response(200, json={"data": [{"embedding": long, "index": 1}, {"embedding": [1.0] + [0.0] * 1023, "index": 0}]})
    ])
    out = OpenAIEmbeddingProvider("key", "model", "https://host/v1/", client=client).embed_batch(["a", "b"], "query")
    assert str(calls[0].url) == "https://host/v1/embeddings"
    assert calls[0].headers["authorization"] == "Bearer key"
    assert json.loads(calls[0].content) == {"model": "model", "input": ["query: a", "query: b"]}
    assert out[0][0] == 1.0 and out[1][:2] == [0.6, 0.8] and len(out[1]) == EMBEDDING_DIMENSIONS


def test_openai_input_type_style_sends_the_kind_beside_bare_input():
    calls, client = recording([httpx.Response(200, json={"data": [{"embedding": VALUES}]})])
    OpenAIEmbeddingProvider("k", "m", "https://h", "input_type", client=client).embed("t")
    assert json.loads(calls[0].content) == {"model": "m", "input": ["t"], "input_type": "passage"}


def test_openai_retries_a_retryable_status_then_refuses_a_short_vector(monkeypatch):
    monkeypatch.setattr("tessera.lib.openai_compatible.time.sleep", lambda _s: None)
    _, client = recording([
        httpx.Response(429, headers={"retry-after": "1"}, text="slow down"),
        httpx.Response(200, json={"data": [{"embedding": [1.0, 2.0]}]}),
    ])
    with pytest.raises(RuntimeError, match=f"m returned 2 dimensions, need at least {EMBEDDING_DIMENSIONS}"):
        OpenAIEmbeddingProvider("k", "m", "https://h", client=client).embed("t")

    _, client = recording([httpx.Response(400, text="bad")])
    with pytest.raises(RuntimeError, match="embeddings request failed: 400 bad"):
        OpenAIEmbeddingProvider("k", "m", "https://h", client=client).embed("t")


# Expected values come from running Node's Number(), followed by the reference's TTL/retry rules.
@pytest.mark.parametrize(("raw", "expected"), [
    ("", 7), ("  90 ", 90), ("2.9", 2), ("1_000", 7), ("0", 7), ("-5", 7), ("inf", 7), ("nan", 7), ("x", 7),
    ("0x10", 16), ("0X10", 16), ("0o10", 8), ("0b10", 2), ("+0x10", 7), ("-0x10", 7),
    ("\u0661\u0662", 7), ("\uff11\uff12", 7), ("\u008512\u0085", 7), ("\x1c12\x1c", 7), ("\ufeff12\ufeff", 12), ("1e2", 100),
])
def test_ttl_reads_like_number(raw, expected):
    from tessera.lib.cache import ttl_from_env

    assert ttl_from_env(raw, 7) == expected


@pytest.mark.parametrize(("raw", "expected"), [
    ("0x10", 16), ("0o10", 8), ("0b10", 2), ("+0x10", 0.5), ("1_000", 0.5),
    ("2.9", 2.9), ("1e2", 100), ("Infinity", 0.5), (None, 0.5),
])
def test_openai_honours_retry_after_with_number_semantics(monkeypatch, raw, expected):
    delays = []
    monkeypatch.setattr("tessera.lib.openai_compatible.time.sleep", delays.append)
    monkeypatch.setattr("tessera.lib.openai_compatible.random.random", lambda: 0)
    _, client = recording([
        httpx.Response(429, headers={"retry-after": raw} if raw is not None else {}),
        httpx.Response(200, json={"data": [{"embedding": VALUES}]}),
    ])
    OpenAIEmbeddingProvider("k", "m", "https://h", client=client).embed("t")
    assert delays == [expected]


# --- input styles and exact width (PV-04, #197) -----------------------------------------------------------------------------

QWEN_QUERY = "Instruct: Given a news search query, retrieve relevant news articles\nQuery:{}"


@pytest.mark.parametrize(
    ("style", "kind", "expected"),
    [
        ("plain", "passage", ["a", "b"]),
        ("plain", "query", ["a", "b"]),
        ("instruct", "passage", ["a", "b"]),
        ("instruct", "query", [QWEN_QUERY.format("a"), QWEN_QUERY.format("b")]),
    ],
)
def test_plain_and_instruct_send_the_texts_described(style, kind, expected):
    calls, client = recording([httpx.Response(200, json={"data": [{"embedding": VALUES}, {"embedding": VALUES}]})])
    OpenAIEmbeddingProvider("k", "m", "https://h", style, client=client).embed_batch(["a", "b"], kind)
    assert json.loads(calls[0].content) == {"model": "m", "input": expected}


def test_selection_accepts_the_two_new_styles():
    base = {"embedding_api_key": "k", "embedding_model": "m", "embedding_api_base": "https://h"}
    for style in ("plain", "instruct"):
        assert create_embedding_provider(settings(**base, embedding_input_style=style)).input_style == style


def test_an_exact_provider_refuses_a_wider_vector_that_the_default_truncates():
    wide = [1.0] + [0.0] * EMBEDDING_DIMENSIONS
    _, client = recording([httpx.Response(200, json={"data": [{"embedding": wide}]})])
    assert len(OpenAIEmbeddingProvider("k", "m", "https://h", client=client).embed("t")) == EMBEDDING_DIMENSIONS
    _, client = recording([httpx.Response(200, json={"data": [{"embedding": wide}]})])
    with pytest.raises(WrongDimensions, match="m returned 1025 dimensions, need exactly 1024"):
        OpenAIEmbeddingProvider("k", "m", "https://h", client=client, exact_dimensions=True).embed("t")


def test_embedding_text_is_cut_to_what_bge_m3_on_workers_ai_accepts():
    """PV-22: Workers AI refuses bge-m3 input past 8,192 tokens (error 8007); 24,000 characters is what PV-21 measured it on."""
    assert embedding_text("Title", "short body") == "Title\nshort body"
    long = embedding_text("Title", "x" * 30_000)
    assert len(long) == 24_000 and long.startswith("Title\nxxx")
