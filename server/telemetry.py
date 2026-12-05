"""Opt-in OpenTelemetry for semcode: SDK setup, instruments and the MCP metrics middleware.

Nothing is installed unless an OTLP endpoint is configured through the standard
``OTEL_EXPORTER_OTLP_*`` variables. Without one the OpenTelemetry API stays a no-op,
so the instruments below record nothing and cost almost nothing.

Every instrument and attribute name lives in this module: the MCP and GenAI semantic
conventions are still at Development status, so a rename should touch one file.
"""

from __future__ import annotations

import functools
import logging
import os
import time
from collections.abc import Awaitable, Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from importlib.metadata import PackageNotFoundError, version
from typing import TYPE_CHECKING, Any

import httpx
from mcp.shared.exceptions import MCPError
from mcp_types import INVALID_PARAMS, CallToolResult
from opentelemetry import metrics, trace
from opentelemetry.trace import SpanKind
from pydantic import ValidationError

if TYPE_CHECKING:
    from mcp.server.context import CallNext, HandlerResult, ServerRequestContext
    from opentelemetry.metrics import Meter
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.trace import Span, Tracer

logger = logging.getLogger(__name__)

# --- Names -----------------------------------------------------------------------------

INSTRUMENTATION_NAME = "semcode"

METRIC_OPERATION_DURATION = "mcp.server.operation.duration"
METRIC_TOOL_RESULT_SIZE = "semcode.tool.result.size"
METRIC_SEARCH_RESULTS = "semcode.search.results"
METRIC_CACHE_REQUESTS = "semcode.cache.requests"
METRIC_EMBEDDINGS_DURATION = "gen_ai.client.embeddings.duration"
METRIC_EMBEDDINGS_INPUT_TOKENS = "gen_ai.client.embeddings.operation.input_tokens"
METRIC_RETRIES = "semcode.retries"
METRIC_INDEX_DURATION = "semcode.index.duration"
METRIC_INDEX_FILES = "semcode.index.files"
METRIC_INDEX_CHUNKS = "semcode.index.chunks"
METRIC_HISTORY_COMMITS = "semcode.history.commits"

ATTR_METHOD = "mcp.method.name"
ATTR_PROTOCOL_VERSION = "mcp.protocol.version"
ATTR_TOOL_NAME = "gen_ai.tool.name"
ATTR_ERROR_TYPE = "error.type"
ATTR_NETWORK_TRANSPORT = "network.transport"
ATTR_CLIENT_NAME = "semcode.client.name"
ATTR_TOOL_OUTCOME = "semcode.tool.outcome"
ATTR_CACHE_RESULT = "semcode.cache.result"
ATTR_OPERATION_NAME = "gen_ai.operation.name"
ATTR_PROVIDER_NAME = "gen_ai.provider.name"
ATTR_REQUEST_MODEL = "gen_ai.request.model"
ATTR_USAGE_INPUT_TOKENS = "gen_ai.usage.input_tokens"
ATTR_EMBEDDING_PURPOSE = "semcode.embedding.purpose"
ATTR_RETRIEVAL_TOP_K = "gen_ai.retrieval.top_k"
ATTR_RETRIEVAL_QUERY_TEXT = "gen_ai.retrieval.query.text"
ATTR_DEPENDENCY = "semcode.dependency"
ATTR_RETRY_REASON = "semcode.retry.reason"
ATTR_SERVICE = "semcode.service"
ATTR_INDEX_KIND = "semcode.index.kind"
ATTR_FILE_OUTCOME = "semcode.file.outcome"
ATTR_COMMIT_OUTCOME = "semcode.commit.outcome"

INDEX_KIND_CODE = "code"
INDEX_KIND_HISTORY = "history"
# Span names: "semcode.index {service}" / "semcode.history {service}", and
# "<prefix>.<phase>" for the phases underneath.
_INDEX_SPAN_PREFIX = {
    INDEX_KIND_CODE: "semcode.index",
    INDEX_KIND_HISTORY: "semcode.history",
}

FILE_INDEXED = "indexed"
FILE_SKIPPED = "skipped"
FILE_EMPTY = "empty"
FILE_FAILED = "failed"

COMMIT_NEW = "new"
COMMIT_SKIPPED = "skipped"
COMMIT_DIFF_UPDATED = "diff_updated"

OPERATION_EMBEDDINGS = "embeddings"
OPERATION_RETRIEVAL = "retrieval"

PURPOSE_QUERY = "query"
PURPOSE_INDEX = "index"
PURPOSE_HISTORY = "history"

RETRY_RATE_LIMIT = "rate_limit"
RETRY_5XX = "5xx"
RETRY_TRANSPORT = "transport"

# Query text recorded on retrieval spans (only with TELEMETRY_CAPTURE_CONTENT) is cut here.
MAX_QUERY_TEXT_CHARS = 500

OUTCOME_OK = "ok"
OUTCOME_EMPTY = "empty"
OUTCOME_NOT_FOUND = "not_found"
OUTCOME_UPSTREAM_ERROR = "upstream_error"
OUTCOME_ERROR = "error"
_RECORDABLE_OUTCOMES = frozenset(
    {OUTCOME_OK, OUTCOME_EMPTY, OUTCOME_NOT_FOUND, OUTCOME_UPSTREAM_ERROR}
)

CACHE_HIT = "hit"
CACHE_MISS = "miss"
CACHE_BYPASS = "bypass"

# Matches the SDK's OpenTelemetryMiddleware for a result with isError: true.
ERROR_TYPE_TOOL_ERROR = "tool_error"

# Semconv buckets for mcp.server.operation.duration, in seconds.
DURATION_BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300)
# Result text characters. 40k ≈ Claude Code's 10k-token warning, 50k is its
# persist-to-disk limit, and 100k ≈ its default 25k-token cap.
RESULT_SIZE_BUCKETS = (
    500,
    1000,
    2000,
    5000,
    10000,
    20000,
    40000,
    50000,
    100000,
    200000,
)
# The lowest bucket (≤ 0) gives the zero-result rate.
SEARCH_RESULT_BUCKETS = (0, 1, 2, 5, 10, 20, 50)
# Indexing runs, in seconds: from an incremental no-op to a multi-hour first index.
INDEX_DURATION_BUCKETS = (1, 5, 10, 30, 60, 120, 300, 600, 1200, 1800, 3600, 7200)
# Semconv buckets for the GenAI embeddings metrics.
EMBEDDINGS_DURATION_BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60)
EMBEDDINGS_TOKEN_BUCKETS = (
    1,
    4,
    16,
    64,
    256,
    1024,
    4096,
    16384,
    65536,
    262144,
    1048576,
    4194304,
    16777216,
    67108864,
)

UNKNOWN = "unknown"
OTHER = "other"

# clientInfo.name is client-controlled, so raw values could grow metric cardinality
# without bound on an exposed server. Map them onto a small set instead; the first
# matching substring wins, so more specific entries come first.
_CLIENT_RULES: tuple[tuple[str, str], ...] = (
    ("claude-code", "claude-code"),
    ("claude", "claude-ai"),
    ("cursor", "cursor"),
    ("windsurf", "windsurf"),
    ("visual studio code", "vscode"),
    ("vscode", "vscode"),
    ("cline", "cline"),
    ("zed", "zed"),
    ("codex", "codex"),
    ("gemini", "gemini-cli"),
    ("inspector", "mcp-inspector"),
)


def _service_version() -> str:
    try:
        return version("semcode")
    except PackageNotFoundError:  # pragma: no cover
        return "0.0.0"


# --- Instruments -----------------------------------------------------------------------


class Telemetry:
    """The instruments semcode records to, built from an injectable meter and tracer.

    OpenTelemetry's global providers can be set only once per process, so tests
    build their own instance on an in-memory provider and install it with
    `set_telemetry` instead of touching the globals.
    """

    def __init__(self, meter: Meter, tracer: Tracer | None = None) -> None:
        self.tracer = tracer or trace.get_tracer(
            INSTRUMENTATION_NAME, _service_version()
        )
        self.operation_duration = meter.create_histogram(
            METRIC_OPERATION_DURATION,
            unit="s",
            description="Duration of MCP messages handled by the server.",
            explicit_bucket_boundaries_advisory=DURATION_BUCKETS,
        )
        self.tool_result_size = meter.create_histogram(
            METRIC_TOOL_RESULT_SIZE,
            unit="{char}",
            description="Characters of text returned by a tool call.",
            explicit_bucket_boundaries_advisory=RESULT_SIZE_BUCKETS,
        )
        self.search_results = meter.create_histogram(
            METRIC_SEARCH_RESULTS,
            unit="{result}",
            description="Results returned by a search tool call.",
            explicit_bucket_boundaries_advisory=SEARCH_RESULT_BUCKETS,
        )
        self.cache_requests = meter.create_counter(
            METRIC_CACHE_REQUESTS,
            unit="{request}",
            description="get_code_context file-content cache lookups.",
        )
        self.embeddings_duration = meter.create_histogram(
            METRIC_EMBEDDINGS_DURATION,
            unit="s",
            description="Duration of embedding API requests.",
            explicit_bucket_boundaries_advisory=EMBEDDINGS_DURATION_BUCKETS,
        )
        self.embeddings_input_tokens = meter.create_histogram(
            METRIC_EMBEDDINGS_INPUT_TOKENS,
            unit="{token}",
            description="Input tokens per embedding API request, as the provider reports them.",
            explicit_bucket_boundaries_advisory=EMBEDDINGS_TOKEN_BUCKETS,
        )
        self.retries = meter.create_counter(
            METRIC_RETRIES,
            unit="{retry}",
            description="Outbound requests retried after a rate limit, 5xx or transport error.",
        )
        self.index_duration = meter.create_histogram(
            METRIC_INDEX_DURATION,
            unit="s",
            description="Duration of one service's code or history indexing run.",
            explicit_bucket_boundaries_advisory=INDEX_DURATION_BUCKETS,
        )
        self.index_files = meter.create_counter(
            METRIC_INDEX_FILES,
            unit="{file}",
            description="Files seen by code indexing, by outcome.",
        )
        self.index_chunks = meter.create_counter(
            METRIC_INDEX_CHUNKS,
            unit="{chunk}",
            description="Symbols (chunks) written by code indexing.",
        )
        self.history_commits = meter.create_counter(
            METRIC_HISTORY_COMMITS,
            unit="{commit}",
            description="Commits seen by history indexing, by outcome.",
        )


# Built on the global API meter: a no-op until setup_telemetry installs a provider,
# after which the proxy forwards to the real one.
_telemetry = Telemetry(metrics.get_meter(INSTRUMENTATION_NAME, _service_version()))


def get_telemetry() -> Telemetry:
    return _telemetry


def set_telemetry(telemetry: Telemetry) -> Telemetry:
    """Install *telemetry* and return the previous instance (for tests to restore)."""
    global _telemetry
    previous, _telemetry = _telemetry, telemetry
    return previous


# --- Per-call state --------------------------------------------------------------------

# Set by the middleware around each tools/call. Tools mutate the dict (never re-set
# the variable) so the middleware, which holds the same dict, sees what they recorded.
_call_state: ContextVar[dict[str, Any] | None] = ContextVar(
    "semcode_call_state", default=None
)


def record_outcome(outcome: str) -> None:
    """Label the current tool call's outcome; a no-op outside a tool call."""
    if outcome not in _RECORDABLE_OUTCOMES:
        raise ValueError(f"unknown tool outcome {outcome!r}")
    state = _call_state.get()
    if state is not None:
        state["outcome"] = outcome


def record_results(count: int) -> None:
    """Record how many results the current search returned; a no-op outside a tool call."""
    state = _call_state.get()
    if state is not None:
        state["results"] = count


def record_cache(result: str) -> None:
    """Count one get_code_context cache lookup as hit, miss or bypass."""
    _telemetry.cache_requests.add(1, {ATTR_CACHE_RESULT: result})


# --- Embeddings, retrieval and retries --------------------------------------------------

# Which work an embedding request belongs to. It can't be inferred from the method
# called (several providers implement embed_query with embed_batch), so the indexing
# pipelines set it; everything else is a search query. ContextVars are copied into
# tasks created inside, so the pipelines' gather/create_task children inherit it.
_embedding_purpose: ContextVar[str] = ContextVar(
    "semcode_embedding_purpose", default=PURPOSE_QUERY
)


def current_embedding_purpose() -> str:
    return _embedding_purpose.get()


def with_embedding_purpose[F: Callable[..., Awaitable[Any]]](
    purpose: str,
) -> Callable[[F], F]:
    """Decorate an async function so embeddings made while it runs carry *purpose*."""

    def decorate(fn: F) -> F:
        @functools.wraps(fn)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            token = _embedding_purpose.set(purpose)
            try:
                return await fn(*args, **kwargs)
            finally:
                _embedding_purpose.reset(token)

        return wrapper  # type: ignore[return-value]

    return decorate


class EmbeddingCall:
    """Handle for one embedding request; set `input_tokens` once the response is parsed."""

    def __init__(self) -> None:
        self.input_tokens: int | None = None


@contextmanager
def embedding_operation(system: str, model: str | None) -> Iterator[EmbeddingCall]:
    """Wrap one embedding API request in a CLIENT span and record its metrics.

    *system* is the ``EMBEDDINGS_PROVIDER`` value (``gen_ai.provider.name``); *model*
    is omitted for providers whose model semcode doesn't configure (local TEI).
    """
    call = EmbeddingCall()
    attrs: dict[str, str] = {
        ATTR_OPERATION_NAME: OPERATION_EMBEDDINGS,
        ATTR_PROVIDER_NAME: system,
        ATTR_EMBEDDING_PURPOSE: current_embedding_purpose(),
    }
    if model:
        attrs[ATTR_REQUEST_MODEL] = model
    name = f"{OPERATION_EMBEDDINGS} {model}" if model else OPERATION_EMBEDDINGS
    error_type: str | None = None
    start = time.perf_counter()
    with _telemetry.tracer.start_as_current_span(
        name, kind=SpanKind.CLIENT, attributes=attrs
    ) as span:
        try:
            yield call
        except Exception as exc:
            error_type = type(exc).__qualname__
            raise
        finally:
            elapsed = time.perf_counter() - start
            metric_attrs = dict(attrs)
            if error_type is not None:
                metric_attrs[ATTR_ERROR_TYPE] = error_type
                span.set_attribute(ATTR_ERROR_TYPE, error_type)
            _telemetry.embeddings_duration.record(elapsed, metric_attrs)
            if call.input_tokens is not None:
                span.set_attribute(ATTR_USAGE_INPUT_TOKENS, call.input_tokens)
                _telemetry.embeddings_input_tokens.record(call.input_tokens, attrs)


@contextmanager
def retrieval_span(top_k: int, query: str, *, capture_content: bool) -> Iterator[None]:
    """Wrap a search (query embedding + vector search) in an INTERNAL ``retrieval`` span.

    The query text is recorded only when *capture_content* is true
    (``TELEMETRY_CAPTURE_CONTENT``), truncated. Results are never recorded.
    """
    attrs: dict[str, str | int] = {
        ATTR_OPERATION_NAME: OPERATION_RETRIEVAL,
        ATTR_RETRIEVAL_TOP_K: top_k,
    }
    if capture_content:
        attrs[ATTR_RETRIEVAL_QUERY_TEXT] = query[:MAX_QUERY_TEXT_CHARS]
    with _telemetry.tracer.start_as_current_span(
        OPERATION_RETRIEVAL, kind=SpanKind.INTERNAL, attributes=attrs
    ):
        yield


def record_retry(dependency: str, reason: str) -> None:
    """Count one retried outbound request (*reason*: rate_limit, 5xx or transport)."""
    _telemetry.retries.add(1, {ATTR_DEPENDENCY: dependency, ATTR_RETRY_REASON: reason})


# --- Indexing runs ---------------------------------------------------------------------


class IndexRun:
    """One service's indexing run: phase spans, counts and the run's outcome."""

    def __init__(self, kind: str, service: str, span: Span) -> None:
        self.kind = kind
        self.service = service
        self.error_type: str | None = None
        self._span = span
        self._prefix = _INDEX_SPAN_PREFIX[kind]

    @contextmanager
    def phase(self, name: str) -> Iterator[None]:
        """A child span for one phase (discovery, fetch_parse, embed, upsert, ...)."""
        with _telemetry.tracer.start_as_current_span(f"{self._prefix}.{name}"):
            yield

    def fail(self, error_type: str) -> None:
        """Mark the run failed when it ends without raising (e.g. an error result)."""
        self.error_type = error_type

    def record_files(self, outcome: str, count: int) -> None:
        self._count(_telemetry.index_files, ATTR_FILE_OUTCOME, outcome, count, "files")

    def record_chunks(self, count: int) -> None:
        _telemetry.index_chunks.add(count, {ATTR_SERVICE: self.service})
        self._span.set_attribute("semcode.index.chunks", count)

    def record_commits(self, outcome: str, count: int) -> None:
        self._count(
            _telemetry.history_commits, ATTR_COMMIT_OUTCOME, outcome, count, "commits"
        )

    def _count(
        self, counter: Any, attr: str, outcome: str, count: int, noun: str
    ) -> None:
        counter.add(count, {ATTR_SERVICE: self.service, attr: outcome})
        self._span.set_attribute(f"{self._prefix}.{noun}.{outcome}", count)


@contextmanager
def index_run(kind: str, service: str) -> Iterator[IndexRun]:
    """Wrap one service's indexing run in a root span and record its duration.

    Never one span per file: phases get a span each (per batch at most), and
    per-file outcomes are counters.
    """
    attrs = {ATTR_SERVICE: service, ATTR_INDEX_KIND: kind}
    start = time.perf_counter()
    with _telemetry.tracer.start_as_current_span(
        f"{_INDEX_SPAN_PREFIX[kind]} {service}", attributes=attrs
    ) as span:
        run = IndexRun(kind, service, span)
        try:
            yield run
        except BaseException as exc:
            run.error_type = type(exc).__qualname__
            raise
        finally:
            metric_attrs: dict[str, str] = dict(attrs)
            if run.error_type is not None:
                metric_attrs[ATTR_ERROR_TYPE] = run.error_type
                span.set_attribute(ATTR_ERROR_TYPE, run.error_type)
                span.set_status(trace.StatusCode.ERROR)
            _telemetry.index_duration.record(time.perf_counter() - start, metric_attrs)


# --- Middleware ------------------------------------------------------------------------


def normalize_client(name: str | None) -> str:
    if not name:
        return UNKNOWN
    lowered = name.lower()
    for needle, label in _CLIENT_RULES:
        if needle in lowered:
            return label
    return OTHER


def _client_name(ctx: ServerRequestContext[Any, Any]) -> str:
    # On the 2026-07-28 stateless HTTP path there may be no initialize handshake,
    # so client_params can be None.
    params = getattr(ctx.session, "client_params", None)
    info = getattr(params, "client_info", None)
    return normalize_client(getattr(info, "name", None))


def _text_items(result: Any) -> Iterable[str]:
    if isinstance(result, CallToolResult):
        for item in result.content:
            if getattr(item, "type", None) == "text":
                yield item.text
    elif isinstance(result, dict):
        for item in result.get("content") or []:
            if isinstance(item, dict) and item.get("type") == "text":
                yield item.get("text") or ""


def _is_tool_error(result: Any) -> bool:
    match result:
        case CallToolResult(is_error=True) | {"isError": True}:
            return True
        case _:
            return False


def make_metrics_middleware(
    known_tools: Iterable[str], transport: str
) -> Callable[[ServerRequestContext[Any, Any], CallNext], Awaitable[HandlerResult]]:
    """Build the middleware that records semcode's per-message metrics.

    *known_tools* bounds ``gen_ai.tool.name``: a name the server doesn't register
    (client-controlled) is recorded as ``unknown``. *transport* is the configured
    MCP transport (``stdio`` → ``pipe``, anything else → ``tcp``).
    """
    tools = frozenset(known_tools)
    network_transport = "pipe" if transport == "stdio" else "tcp"

    async def metrics_middleware(
        ctx: ServerRequestContext[Any, Any], call_next: CallNext
    ) -> HandlerResult:
        is_tool_call = ctx.method == "tools/call"
        state: dict[str, Any] = {}
        token = _call_state.set(state) if is_tool_call else None
        error_type: str | None = None
        result: Any = None
        start = time.perf_counter()
        try:
            result = await call_next(ctx)
            return result
        except MCPError as exc:
            error_type = str(exc.error.code)
            raise
        except ValidationError:
            error_type = str(INVALID_PARAMS)
            raise
        except Exception as exc:
            error_type = type(exc).__qualname__
            raise
        finally:
            elapsed = time.perf_counter() - start
            if token is not None:
                _call_state.reset(token)
            try:
                _record(ctx, state, result, error_type, elapsed, is_tool_call)
            except Exception:  # telemetry must never break a request
                logger.debug("Failed to record MCP metrics", exc_info=True)

    def _record(
        ctx: ServerRequestContext[Any, Any],
        state: dict[str, Any],
        result: Any,
        error_type: str | None,
        elapsed: float,
        is_tool_call: bool,
    ) -> None:
        attrs: dict[str, str] = {
            ATTR_METHOD: ctx.method,
            ATTR_NETWORK_TRANSPORT: network_transport,
            ATTR_CLIENT_NAME: _client_name(ctx),
        }
        if ctx.protocol_version:
            attrs[ATTR_PROTOCOL_VERSION] = ctx.protocol_version
        if not is_tool_call:
            if error_type is not None:
                attrs[ATTR_ERROR_TYPE] = error_type
            _telemetry.operation_duration.record(elapsed, attrs)
            return

        name = (ctx.params or {}).get("name")
        tool = name if isinstance(name, str) and name in tools else UNKNOWN
        attrs[ATTR_TOOL_NAME] = tool
        if error_type is None and _is_tool_error(result):
            error_type = ERROR_TYPE_TOOL_ERROR
        if error_type is not None:
            attrs[ATTR_ERROR_TYPE] = error_type
            attrs[ATTR_TOOL_OUTCOME] = OUTCOME_ERROR
        else:
            attrs[ATTR_TOOL_OUTCOME] = state.get("outcome", OUTCOME_OK)
        _telemetry.operation_duration.record(elapsed, attrs)

        tool_attrs = {ATTR_TOOL_NAME: tool, ATTR_TOOL_OUTCOME: attrs[ATTR_TOOL_OUTCOME]}
        if result is not None:
            chars = sum(len(text) for text in _text_items(result))
            _telemetry.tool_result_size.record(chars, tool_attrs)
        if "results" in state:
            _telemetry.search_results.record(state["results"], {ATTR_TOOL_NAME: tool})

    return metrics_middleware


# --- Outbound HTTP ---------------------------------------------------------------------

# The httpx instrumentation records the full request URL. For GitHub/GitLab that names
# repos and file paths, which must not leave the server, so keep scheme and host only.
_URL_ATTRIBUTES = ("url.full", "http.url")


def _redact_span_url(span: Span, request: Any) -> None:
    if not span.is_recording():
        return
    url = (
        request.url
        if isinstance(request.url, httpx.URL)
        else httpx.URL(str(request.url))
    )
    redacted = f"{url.scheme}://{url.netloc.decode('ascii', errors='replace')}"
    recorded = getattr(span, "attributes", None) or {}
    for key in _URL_ATTRIBUTES:
        if key in recorded:
            span.set_attribute(key, redacted)


async def _async_redact_span_url(span: Span, request: Any) -> None:
    _redact_span_url(span, request)


# --- SDK setup -------------------------------------------------------------------------

_ENDPOINT_VARS = (
    "OTEL_EXPORTER_OTLP_ENDPOINT",
    "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
    "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT",
)

_providers: tuple[TracerProvider, MeterProvider] | None = None


def telemetry_configured(environ: dict[str, str] | None = None) -> bool:
    env = os.environ if environ is None else environ
    if env.get("OTEL_SDK_DISABLED", "").strip().lower() == "true":
        return False
    return any(env.get(var, "").strip() for var in _ENDPOINT_VARS)


def _build_resource() -> Resource:
    from opentelemetry.sdk.resources import SERVICE_NAME, SERVICE_VERSION, Resource

    attributes = {SERVICE_VERSION: _service_version()}
    if not os.environ.get("OTEL_SERVICE_NAME"):
        attributes[SERVICE_NAME] = INSTRUMENTATION_NAME
    # Resource.create merges OTEL_RESOURCE_ATTRIBUTES and OTEL_SERVICE_NAME on top.
    return Resource.create(attributes)


def _build_providers(resource: Resource) -> tuple[TracerProvider, MeterProvider]:
    """Build OTLP/HTTP trace and metric providers without installing them.

    Never a console exporter: on stdio it would write to stdout and corrupt the
    JSON-RPC stream.
    """
    from opentelemetry.exporter.otlp.proto.http.metric_exporter import (
        OTLPMetricExporter,
    )
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    meter_provider = MeterProvider(
        resource=resource,
        metric_readers=[PeriodicExportingMetricReader(OTLPMetricExporter())],
    )
    return tracer_provider, meter_provider


def setup_telemetry() -> bool:
    """Install the OpenTelemetry SDK if an OTLP endpoint is configured.

    Returns whether telemetry was turned on. Must run before any httpx client is
    created so the httpx instrumentation covers it.
    """
    global _providers
    if _providers is not None:
        return True
    if not telemetry_configured():
        return False

    # The httpx instrumentation defaults to the old HTTP semconv (http.client.duration
    # in ms, no server.address), which can't tell the embedding API from GitHub or
    # Qdrant. Opt in to the stable one unless the user chose otherwise. It is read
    # once, when the instrumentation initializes, so this must come before it.
    os.environ.setdefault("OTEL_SEMCONV_STABILITY_OPT_IN", "http")

    from opentelemetry import trace
    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor

    tracer_provider, meter_provider = _build_providers(_build_resource())
    trace.set_tracer_provider(tracer_provider)
    metrics.set_meter_provider(meter_provider)
    HTTPXClientInstrumentor().instrument(
        request_hook=_redact_span_url, async_request_hook=_async_redact_span_url
    )
    _providers = (tracer_provider, meter_provider)
    logger.info("OpenTelemetry export is on (OTLP over HTTP).")
    return True


def shutdown_telemetry() -> None:
    """Flush and shut down the providers; a no-op when telemetry is off."""
    global _providers
    if _providers is None:
        return
    tracer_provider, meter_provider = _providers
    _providers = None
    for provider in (tracer_provider, meter_provider):
        try:
            provider.shutdown()
        except Exception:  # shutdown is best effort
            logger.warning(
                "Failed to shut down %s", type(provider).__name__, exc_info=True
            )
