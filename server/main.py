from __future__ import annotations

import ipaddress
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import PackageNotFoundError, version

import uvicorn
from mcp.server.mcpserver import MCPServer
from starlette.applications import Starlette

from server.config import settings
from server.embeddings import close_embedding_provider, get_embedding_provider
from server.embeddings.bm25 import (
    close_sparse_embedding_provider,
    get_sparse_embedding_provider,
)
from server.http_auth import BearerTokenMiddleware
from server.state import (
    get_commit_store,
    get_service_registry,
    get_store,
    set_commit_store,
    set_service_registry,
    set_store,
)
from server.store.client import is_cleartext_remote
from server.store.commit_store import CommitStore
from server.store.qdrant import QdrantStore
from server.store.service_registry import ServiceRegistry
from server.telemetry import (
    make_metrics_middleware,
    setup_telemetry,
    shutdown_telemetry,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: MCPServer) -> AsyncIterator[None]:
    logger.info("Starting semcode MCP server...")
    if settings.qdrant_api_key is not None and is_cleartext_remote(settings.qdrant_url):
        logger.warning(
            "QDRANT_API_KEY is set but QDRANT_URL (%s) is plain http to a non-local "
            "host, so the key is sent in cleartext. Use https://.",
            settings.qdrant_url,
        )
    embedder = get_embedding_provider()
    logger.info(
        "Embedding provider: %s (dimensions=%d)",
        settings.embeddings_provider,
        embedder.dimensions,
    )

    store = QdrantStore(dimensions=embedder.dimensions)
    await store.ensure_collection()
    set_store(store)

    commit_store = CommitStore(dimensions=embedder.dimensions)
    await commit_store.ensure_collection()
    set_commit_store(commit_store)

    # Warm the single BM25 model at startup so the first query does not pay the
    # load cost; indexing and search share this one instance.
    get_sparse_embedding_provider()

    set_service_registry(ServiceRegistry())

    logger.info(
        "Qdrant collections ready. Use `reindex` / `index_history` MCP tools to index services."
    )
    yield
    try:
        await get_store().close()
        await get_commit_store().close()
        await get_service_registry().close()
    except RuntimeError:
        pass
    await close_embedding_provider()
    await close_sparse_embedding_provider()
    shutdown_telemetry()
    logger.info("semcode MCP server stopped.")


# For streamable-http and sse we drive the Starlette app's lifespan ourselves (see main),
# so the per-MCP-session lifespan would re-init the store on every client connect.
_HTTP_TRANSPORTS = {"streamable-http", "sse"}

try:
    # Reported to clients as serverInfo.version; sourced from pyproject so there is
    # no second place to bump. Absent only if the package isn't installed (e.g. a
    # bare source checkout), which must not be fatal at import time.
    _VERSION = version("semcode")
except PackageNotFoundError:  # pragma: no cover
    _VERSION = "0.0.0"

mcp = MCPServer(
    "semcode",
    version=_VERSION,
    instructions=(
        "Semantic code search across microservices codebases. Hybrid retrieval "
        "(dense embeddings + BM25) over symbols parsed with Tree-sitter. Supports "
        "Go, Java, Python, TypeScript/JavaScript (React), Rust, C#, C, C++, Ruby, "
        "PHP, Kotlin, Scala, Swift, Dart, Bash, SQL, Lua, R, Dockerfile, Docker "
        "Compose, Markdown, JSON, HTML, CSS, and XML."
    ),
    lifespan=lifespan if settings.mcp_transport not in _HTTP_TRANSPORTS else None,
)


def _wrap_http_lifespan(app: Starlette) -> None:
    original = app.router.lifespan_context

    @asynccontextmanager
    async def combined(scope_app: Starlette) -> AsyncIterator[None]:
        async with lifespan(mcp), original(scope_app):
            yield

    app.router.lifespan_context = combined


def build_http_app() -> Starlette:
    # `host` must match the bind address: the app factories auto-enable DNS
    # rebinding protection (allowed_hosts = localhost only) when host is a
    # loopback address, which would reject container traffic on 0.0.0.0.
    #
    # `stateless_http` only exists on the streamable-http factory; SSE is
    # session-based by construction, so the setting is inert there.
    if settings.mcp_transport == "streamable-http":
        app = mcp.streamable_http_app(
            host=settings.mcp_host,
            stateless_http=settings.mcp_stateless_http,
        )
    else:
        app = mcp.sse_app(host=settings.mcp_host)
    _wrap_http_lifespan(app)
    # Wraps the whole app, so it covers the MCP endpoint and the custom /reindex routes.
    if settings.mcp_auth_token is not None:
        app.add_middleware(
            BearerTokenMiddleware, token=settings.mcp_auth_token.get_secret_value()
        )
    return app


def _is_loopback_host(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _log_auth_posture() -> None:
    if settings.mcp_transport not in _HTTP_TRANSPORTS:
        if settings.mcp_auth_token is not None:
            logger.info(
                "MCP_AUTH_TOKEN is ignored with MCP_TRANSPORT=%s (no HTTP layer).",
                settings.mcp_transport,
            )
        return
    if settings.mcp_auth_token is not None:
        logger.info("Bearer-token auth is on (MCP_AUTH_TOKEN is set).")
    elif not _is_loopback_host(settings.mcp_host):
        logger.warning(
            "Listening on %s without MCP_AUTH_TOKEN: anyone who can reach port %d can "
            "search the indexed code and call /reindex. This is fine if the port is "
            "published on loopback only (the default docker-compose.yaml); otherwise "
            "set MCP_AUTH_TOKEN.",
            settings.mcp_host,
            settings.mcp_port,
        )


def _register_metrics_middleware() -> None:
    # Appended after the SDK's OpenTelemetryMiddleware, so its span wraps this one.
    # Runs after the tools are registered: their names bound gen_ai.tool.name.
    known_tools = {tool.name for tool in mcp._tool_manager.list_tools()}
    mcp.middleware.append(
        make_metrics_middleware(known_tools, transport=settings.mcp_transport)
    )


def main() -> None:
    # Before anything creates an httpx client, so the httpx instrumentation sees it.
    setup_telemetry()

    from server.prompts.service import register_service_prompts
    from server.prompts.system import register_system_prompts
    from server.routes.reindex import register_http_routes
    from server.tools.history import register_history_tools
    from server.tools.index import register_index_tools
    from server.tools.search import register_search_tools
    from server.tools.stats import register_stats_tools

    register_search_tools(mcp)
    register_index_tools(mcp)
    register_stats_tools(mcp)
    register_history_tools(mcp)
    register_service_prompts(mcp)
    register_system_prompts(mcp)
    register_http_routes(mcp)
    _register_metrics_middleware()
    _log_auth_posture()

    if settings.mcp_transport in _HTTP_TRANSPORTS:
        app = build_http_app()
        uvicorn.run(
            app,
            host=settings.mcp_host,
            port=settings.mcp_port,
            log_level=mcp.settings.log_level.lower(),
        )
    else:
        mcp.run(transport=settings.mcp_transport)


if __name__ == "__main__":
    main()
