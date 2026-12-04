from __future__ import annotations

import asyncio

import httpx
import pytest
import respx

from server.config import settings
from server.embeddings.http_batch import (
    embed_in_batches,
    post_with_retry,
    usage_from_body,
    usage_from_header,
)
from server.telemetry import current_embedding_purpose, with_embedding_purpose
from tests.conftest import OtelRecorder

_URL = "https://example.test/embed"


@pytest.fixture
async def client():
    c = httpx.AsyncClient()
    yield c
    await c.aclose()


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch) -> None:
    async def fake_sleep(_: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)


def _body(n: int, **extra) -> dict:
    return {"data": [{"embedding": [0.1, 0.2]} for _ in range(n)], **extra}


def _extract(data) -> list[list[float]]:
    return [item["embedding"] for item in data["data"]]


async def _embed(client: httpx.AsyncClient, texts: list[str], **kwargs) -> None:
    await embed_in_batches(
        texts,
        client=client,
        url=_URL,
        provider="Voyage",
        batch_size=2,
        make_body=lambda batch: {"input": batch},
        extract=_extract,
        **kwargs,
    )


@respx.mock
async def test_each_batch_records_tokens_span_and_duration(
    client, otel: OtelRecorder
) -> None:
    respx.post(_URL).mock(
        side_effect=[
            httpx.Response(200, json=_body(2, usage={"total_tokens": 40})),
            httpx.Response(200, json=_body(1, usage={"total_tokens": 7})),
        ]
    )

    await _embed(
        client,
        ["a", "b", "c"],
        system="voyage",
        model="voyage-code-3",
        usage=usage_from_body("usage", "total_tokens"),
    )

    spans = otel.spans("embeddings voyage-code-3")
    assert [s.attributes["gen_ai.usage.input_tokens"] for s in spans] == [40, 7]
    attrs = dict(spans[0].attributes)
    assert attrs["gen_ai.operation.name"] == "embeddings"
    assert attrs["gen_ai.provider.name"] == "voyage"
    assert attrs["gen_ai.request.model"] == "voyage-code-3"
    assert attrs["semcode.embedding.purpose"] == "query"

    [tokens] = otel.points("gen_ai.client.embeddings.operation.input_tokens")
    assert (tokens.count, tokens.sum) == (2, 47)
    assert tokens.attributes["gen_ai.provider.name"] == "voyage"
    [duration] = otel.points("gen_ai.client.embeddings.duration")
    assert duration.count == 2
    assert "error.type" not in duration.attributes


@respx.mock
async def test_missing_usage_records_no_tokens(client, otel: OtelRecorder) -> None:
    respx.post(_URL).mock(return_value=httpx.Response(200, json=_body(1)))

    await _embed(
        client, ["a"], system="voyage", usage=usage_from_body("usage", "total_tokens")
    )

    assert otel.points("gen_ai.client.embeddings.operation.input_tokens") == []
    [span] = otel.spans("embeddings")
    assert "gen_ai.usage.input_tokens" not in span.attributes
    assert "gen_ai.request.model" not in span.attributes


@respx.mock
async def test_failed_batch_records_error_type(client, otel: OtelRecorder) -> None:
    respx.post(_URL).mock(return_value=httpx.Response(400, text="bad input"))

    with pytest.raises(httpx.HTTPStatusError):
        await _embed(client, ["a"], system="voyage")

    [duration] = otel.points("gen_ai.client.embeddings.duration")
    assert duration.attributes["error.type"] == "HTTPStatusError"
    [span] = otel.spans()
    assert span.attributes["error.type"] == "HTTPStatusError"


@respx.mock
async def test_system_defaults_to_lowercased_provider(
    client, otel: OtelRecorder
) -> None:
    respx.post(_URL).mock(return_value=httpx.Response(200, json=_body(1)))

    await _embed(client, ["a"])

    [span] = otel.spans()
    assert span.attributes["gen_ai.provider.name"] == "voyage"


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"usage": {"total_tokens": 12}}, 12),
        ({"usage": {}}, None),
        ({}, None),
        ({"usage": {"total_tokens": "12"}}, None),
        ({"usage": {"total_tokens": True}}, None),
        ([[0.1]], None),
    ],
)
def test_usage_from_body(body, expected) -> None:
    resp = httpx.Response(200)
    assert usage_from_body("usage", "total_tokens")(resp, body) == expected


@pytest.mark.parametrize(
    ("headers", "expected"),
    [({"x-compute-tokens": "33"}, 33), ({}, None), ({"x-compute-tokens": "n/a"}, None)],
)
def test_usage_from_header(headers, expected) -> None:
    resp = httpx.Response(200, headers=headers)
    assert usage_from_header("x-compute-tokens")(resp, None) == expected


@pytest.mark.parametrize(
    ("responses", "reason", "count"),
    [
        ([httpx.Response(429), httpx.Response(200, json=_body(1))], "rate_limit", 1),
        ([httpx.Response(503), httpx.Response(200, json=_body(1))], "5xx", 1),
        (
            [httpx.ConnectError("reset"), httpx.Response(200, json=_body(1))],
            "transport",
            1,
        ),
    ],
)
@respx.mock
async def test_retries_are_counted_by_reason(
    client, otel: OtelRecorder, responses, reason, count
) -> None:
    respx.post(_URL).mock(side_effect=responses)

    await post_with_retry(client, _URL, {}, provider="OpenAI", dependency="openai")

    [point] = otel.points("semcode.retries")
    assert point.value == count
    assert dict(point.attributes) == {
        "semcode.dependency": "openai",
        "semcode.retry.reason": reason,
    }


@respx.mock
async def test_final_failed_attempt_is_not_counted_as_a_retry(
    client, otel: OtelRecorder
) -> None:
    respx.post(_URL).mock(return_value=httpx.Response(503))

    with pytest.raises(httpx.HTTPStatusError):
        await post_with_retry(client, _URL, {}, provider="Test", attempts=3)

    [point] = otel.points("semcode.retries")
    assert point.value == 2  # attempts 1 and 2 were retried; the 3rd was not
    assert point.attributes["semcode.dependency"] == "test"


async def test_embedding_purpose_defaults_to_query() -> None:
    assert current_embedding_purpose() == "query"


async def test_embedding_purpose_is_set_for_the_call_and_its_tasks() -> None:
    seen: list[str] = []

    async def child() -> None:
        seen.append(current_embedding_purpose())

    @with_embedding_purpose("index")
    async def run() -> str:
        await asyncio.gather(child(), asyncio.create_task(child()))
        return current_embedding_purpose()

    assert await run() == "index"
    assert seen == ["index", "index"]
    assert current_embedding_purpose() == "query"


@respx.mock
async def test_purpose_reaches_the_embedding_span(client, otel: OtelRecorder) -> None:
    respx.post(_URL).mock(return_value=httpx.Response(200, json=_body(1)))

    @with_embedding_purpose("history")
    async def index() -> None:
        await _embed(client, ["a"], system="voyage")

    await index()

    [span] = otel.spans()
    assert span.attributes["semcode.embedding.purpose"] == "history"


# --- Each provider passes its system, model and token extractor ------------------------


def _openai(monkeypatch):
    from server.embeddings.openai import OpenAIEmbeddingProvider

    monkeypatch.setattr(settings, "openai_api_key", "sk-test")
    monkeypatch.setattr(settings, "openai_embedding_model", "text-embedding-3-small")
    monkeypatch.setattr(settings, "openai_dimensions", None)
    return OpenAIEmbeddingProvider(), settings.openai_url


def _voyage(monkeypatch):
    from server.embeddings.voyage import VoyageEmbeddingProvider

    monkeypatch.setattr(settings, "voyage_api_key", "vk-test")
    monkeypatch.setattr(settings, "voyage_model", "voyage-code-3")
    monkeypatch.setattr(settings, "voyage_dimensions", None)
    return VoyageEmbeddingProvider(), settings.voyage_url


def _jina_api(monkeypatch):
    from server.embeddings.jina_api import _API_URL, JinaApiEmbeddingProvider

    monkeypatch.setattr(settings, "jina_api_key", "jk-test")
    monkeypatch.setattr(settings, "jina_api_model", "jina-code-embeddings-0.5b")
    monkeypatch.setattr(settings, "jina_api_dimensions", None)
    return JinaApiEmbeddingProvider(), _API_URL


def _ollama(monkeypatch):
    from server.embeddings.ollama import OllamaEmbeddingProvider

    monkeypatch.setattr(settings, "ollama_url", "http://ollama.test:11434")
    monkeypatch.setattr(settings, "ollama_model", "nomic-embed-text")
    monkeypatch.setattr(settings, "ollama_dimensions", None)
    return OllamaEmbeddingProvider(), "http://ollama.test:11434/api/embed"


def _tei(monkeypatch):
    from server.embeddings.jina import JinaEmbeddingProvider

    monkeypatch.setattr(settings, "jina_url", "http://tei.test")
    return JinaEmbeddingProvider(), "http://tei.test/embed"


@pytest.mark.parametrize(
    ("make", "response", "system", "model"),
    [
        (
            _openai,
            httpx.Response(
                200,
                json={"data": [{"embedding": [0.1]}], "usage": {"prompt_tokens": 9}},
            ),
            "openai",
            "text-embedding-3-small",
        ),
        (
            _voyage,
            httpx.Response(
                200, json={"data": [{"embedding": [0.1]}], "usage": {"total_tokens": 9}}
            ),
            "voyage",
            "voyage-code-3",
        ),
        (
            _jina_api,
            httpx.Response(
                200, json={"data": [{"embedding": [0.1]}], "usage": {"total_tokens": 9}}
            ),
            "jina-api",
            "jina-code-embeddings-0.5b",
        ),
        (
            _ollama,
            httpx.Response(200, json={"embeddings": [[0.1]], "prompt_eval_count": 9}),
            "ollama",
            "nomic-embed-text",
        ),
        (
            _tei,
            httpx.Response(200, json=[[0.1]], headers={"x-compute-tokens": "9"}),
            "jina",
            None,
        ),
    ],
)
@respx.mock
async def test_provider_reports_tokens(
    monkeypatch, otel: OtelRecorder, make, response, system, model
) -> None:
    provider, url = make(monkeypatch)
    respx.post(url).mock(return_value=response)
    try:
        await provider.embed_query("hello")
    finally:
        await provider.close()

    [span] = otel.spans()
    assert span.attributes["gen_ai.provider.name"] == system
    assert span.attributes.get("gen_ai.request.model") == model
    assert span.attributes["gen_ai.usage.input_tokens"] == 9
