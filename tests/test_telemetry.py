from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import respx
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp.shared.exceptions import MCPError
from opentelemetry import metrics, trace
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from server import telemetry
from server.telemetry import (
    CACHE_HIT,
    OUTCOME_EMPTY,
    OUTCOME_NOT_FOUND,
    OUTCOME_UPSTREAM_ERROR,
    Telemetry,
    make_metrics_middleware,
    normalize_client,
    record_cache,
    record_outcome,
    record_results,
    set_telemetry,
)


@pytest.fixture
def reader() -> Iterator[InMemoryMetricReader]:
    reader = InMemoryMetricReader()
    provider = MeterProvider(metric_readers=[reader])
    previous = set_telemetry(Telemetry(provider.get_meter("test")))
    yield reader
    set_telemetry(previous)
    provider.shutdown()


def _points(reader: InMemoryMetricReader, name: str) -> list[Any]:
    data = reader.get_metrics_data()
    if data is None:
        return []
    return [
        point
        for rm in data.resource_metrics
        for sm in rm.scope_metrics
        for metric in sm.metrics
        if metric.name == name
        for point in metric.data.data_points
    ]


def _tool_points(reader: InMemoryMetricReader, name: str, tool: str) -> list[Any]:
    return [
        p for p in _points(reader, name) if p.attributes.get("gen_ai.tool.name") == tool
    ]


def _build_server() -> MCPServer:
    server = MCPServer("telemetry-test")

    @server.tool()
    async def ok_tool() -> str:
        record_results(3)
        return "x" * 1234

    @server.tool()
    async def empty_tool() -> str:
        record_results(0)
        record_outcome(OUTCOME_EMPTY)
        return "No results found."

    @server.tool()
    async def missing_tool() -> str:
        record_outcome(OUTCOME_NOT_FOUND)
        return "File not found in index"

    @server.tool()
    async def upstream_tool() -> str:
        record_outcome(OUTCOME_UPSTREAM_ERROR)
        return "Failed to fetch"

    @server.tool()
    async def boom_tool() -> str:
        raise RuntimeError("boom")

    known = {t.name for t in server._tool_manager.list_tools()}
    server.middleware.append(make_metrics_middleware(known, transport="stdio"))
    return server


async def _call(tool: str) -> Any:
    # The client is opened inside the test, not in a fixture: an async-generator
    # fixture tears down in another task, which anyio's cancel scopes reject.
    async with Client(_build_server()) as client:
        return await client.call_tool(tool, {})


@pytest.mark.parametrize(
    ("tool", "outcome"),
    [
        ("ok_tool", "ok"),
        ("empty_tool", "empty"),
        ("missing_tool", "not_found"),
        ("upstream_tool", "upstream_error"),
    ],
)
async def test_tool_call_records_duration_with_outcome(
    reader: InMemoryMetricReader, tool: str, outcome: str
) -> None:
    await _call(tool)

    [point] = _tool_points(reader, "mcp.server.operation.duration", tool)
    assert point.count == 1
    attrs = dict(point.attributes)
    assert attrs["semcode.tool.outcome"] == outcome
    assert attrs["mcp.method.name"] == "tools/call"
    assert attrs["network.transport"] == "pipe"
    assert attrs["semcode.client.name"] == "other"  # the SDK client calls itself "mcp"
    assert "mcp.protocol.version" in attrs
    assert "error.type" not in attrs


async def test_tool_outcome_set_inside_the_tool_reaches_the_middleware(
    reader: InMemoryMetricReader,
) -> None:
    # Guards the ContextVar hand-off: if the SDK ran handlers in a task with a copied
    # context and the tool re-set the variable, the middleware would see "ok".
    await _call("empty_tool")

    [size] = _tool_points(reader, "semcode.tool.result.size", "empty_tool")
    assert size.attributes["semcode.tool.outcome"] == "empty"
    [results] = _tool_points(reader, "semcode.search.results", "empty_tool")
    assert results.sum == 0


async def test_result_size_and_search_results_are_recorded(
    reader: InMemoryMetricReader,
) -> None:
    await _call("ok_tool")

    [size] = _tool_points(reader, "semcode.tool.result.size", "ok_tool")
    assert size.sum == 1234
    [results] = _tool_points(reader, "semcode.search.results", "ok_tool")
    assert results.sum == 3


async def test_tool_that_raises_is_an_error_outcome(
    reader: InMemoryMetricReader,
) -> None:
    result = await _call("boom_tool")
    assert result.is_error

    [point] = _tool_points(reader, "mcp.server.operation.duration", "boom_tool")
    assert point.attributes["semcode.tool.outcome"] == "error"
    assert point.attributes["error.type"] == "tool_error"


async def test_unknown_tool_is_bounded_and_timed(reader: InMemoryMetricReader) -> None:
    try:
        result = await _call("no_such_tool")
    except MCPError:
        pass
    else:
        assert result.is_error

    [point] = _tool_points(reader, "mcp.server.operation.duration", "unknown")
    assert point.attributes["semcode.tool.outcome"] == "error"
    assert point.attributes["error.type"]
    assert not _tool_points(reader, "mcp.server.operation.duration", "no_such_tool")


async def test_non_tool_messages_are_timed_without_tool_attributes(
    reader: InMemoryMetricReader,
) -> None:
    async with Client(_build_server()) as client:
        await client.list_tools()

    points = [
        p
        for p in _points(reader, "mcp.server.operation.duration")
        if p.attributes["mcp.method.name"] == "tools/list"
    ]
    assert len(points) == 1
    assert "gen_ai.tool.name" not in points[0].attributes
    assert "semcode.tool.outcome" not in points[0].attributes


def test_record_helpers_are_noops_outside_a_tool_call() -> None:
    record_outcome(OUTCOME_EMPTY)
    record_results(5)


def test_record_outcome_rejects_unknown_labels() -> None:
    with pytest.raises(ValueError):
        record_outcome("weird")


def test_record_cache_counts_by_result(reader: InMemoryMetricReader) -> None:
    record_cache(CACHE_HIT)
    record_cache(CACHE_HIT)

    [point] = _points(reader, "semcode.cache.requests")
    assert point.value == 2
    assert point.attributes["semcode.cache.result"] == "hit"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, "unknown"),
        ("", "unknown"),
        ("claude-code", "claude-code"),
        ("claude-ai", "claude-ai"),
        ("cursor-vscode", "cursor"),
        ("Visual Studio Code", "vscode"),
        ("Zed", "zed"),
        ("codex-mcp-client", "codex"),
        ("totally-new-client", "other"),
    ],
)
def test_normalize_client(raw: str | None, expected: str) -> None:
    assert normalize_client(raw) == expected


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, False),
        ({"OTEL_EXPORTER_OTLP_ENDPOINT": "http://localhost:4318"}, True),
        ({"OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": "http://x/v1/traces"}, True),
        ({"OTEL_EXPORTER_OTLP_METRICS_ENDPOINT": "http://x/v1/metrics"}, True),
        (
            {
                "OTEL_EXPORTER_OTLP_ENDPOINT": "http://localhost:4318",
                "OTEL_SDK_DISABLED": "true",
            },
            False,
        ),
    ],
)
def test_telemetry_configured(env: dict[str, str], expected: bool) -> None:
    assert telemetry.telemetry_configured(env) is expected


def test_setup_telemetry_installs_nothing_without_an_endpoint(monkeypatch) -> None:
    for var in (
        "OTEL_EXPORTER_OTLP_ENDPOINT",
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
        "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT",
    ):
        monkeypatch.delenv(var, raising=False)

    assert telemetry.setup_telemetry() is False
    assert not isinstance(trace.get_tracer_provider(), TracerProvider)
    assert not isinstance(metrics.get_meter_provider(), MeterProvider)
    assert not HTTPXClientInstrumentor().is_instrumented_by_opentelemetry
    telemetry.shutdown_telemetry()  # a no-op when off


def test_build_providers_does_not_touch_globals(monkeypatch) -> None:
    monkeypatch.delenv("OTEL_SERVICE_NAME", raising=False)
    resource = telemetry._build_resource()
    assert resource.attributes["service.name"] == "semcode"
    assert resource.attributes["service.version"]

    tracer_provider, meter_provider = telemetry._build_providers(resource)
    try:
        assert isinstance(tracer_provider, TracerProvider)
        assert isinstance(meter_provider, MeterProvider)
        assert trace.get_tracer_provider() is not tracer_provider
        assert metrics.get_meter_provider() is not meter_provider
    finally:
        tracer_provider.shutdown()
        meter_provider.shutdown()


def test_service_name_from_env_wins(monkeypatch) -> None:
    monkeypatch.setenv("OTEL_SERVICE_NAME", "semcode-prod")
    assert telemetry._build_resource().attributes["service.name"] == "semcode-prod"


async def test_outbound_http_spans_keep_only_scheme_and_host() -> None:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    url = "https://api.github.com/repos/acme/secret-repo/contents/src/Billing.java?ref=main"

    async with httpx.AsyncClient() as client:
        HTTPXClientInstrumentor.instrument_client(
            client,
            tracer_provider=provider,
            request_hook=telemetry._async_redact_span_url,
        )
        with respx.mock:
            respx.get(url).mock(return_value=httpx.Response(200))
            await client.get(url)

    [span] = exporter.get_finished_spans()
    recorded = {
        k: v for k, v in span.attributes.items() if k in ("url.full", "http.url")
    }
    assert recorded
    assert set(recorded.values()) == {"https://api.github.com"}
    assert not any("secret-repo" in str(v) for v in span.attributes.values())
