from __future__ import annotations

from unittest.mock import AsyncMock, patch

import httpx
import pytest

from server.config import ServiceConfig, settings
from server.tools.search import USAGE_OVERFETCH, register_search_tools
from tests.conftest import OtelRecorder
from tests.tools.conftest import StubHit, get_tool


def _tool(name: str):
    return get_tool(register_search_tools, name)


async def test_search_code_reports_no_results(call_state: dict) -> None:
    search_code = _tool("search_code")
    store = AsyncMock()
    store.search.return_value = []

    with (
        patch("server.tools.search.get_embedding_provider") as mock_embedder,
        patch("server.tools.search.get_sparse_embedding_provider") as mock_sparse,
        patch("server.tools.search.get_store", return_value=store),
    ):
        mock_embedder.return_value.embed_query = AsyncMock(return_value=[0.1])
        mock_sparse.return_value.embed_query = AsyncMock(return_value={})
        result = await search_code("find the order service")

    assert result == "No results found."
    assert call_state == {"results": 0, "outcome": "empty"}


async def test_search_code_formats_hits(call_state: dict) -> None:
    search_code = _tool("search_code")
    hit = StubHit(
        payload={
            "symbol_name": "PlaceOrder",
            "symbol_type": "method",
            "file_path": "orders/Order.java",
            "start_line": 10,
            "end_line": 20,
            "service": "orders",
            "language": "java",
            "annotations": ["Transactional"],
            "http_method": "POST",
            "http_route": "/orders",
            "signature": "void placeOrder()",
        },
        score=0.87,
    )
    store = AsyncMock()
    store.search.return_value = [hit]

    with (
        patch("server.tools.search.get_embedding_provider") as mock_embedder,
        patch("server.tools.search.get_sparse_embedding_provider") as mock_sparse,
        patch("server.tools.search.get_store", return_value=store),
    ):
        mock_embedder.return_value.embed_query = AsyncMock(return_value=[0.1])
        mock_sparse.return_value.embed_query = AsyncMock(return_value={})
        result = await search_code("place an order")

    assert "PlaceOrder" in result
    assert "orders/Order.java:10-20" in result
    assert "POST /orders" in result
    assert "Transactional" in result
    assert "0.870" in result
    assert "outcome" not in call_state
    assert call_state["results"] > 0


async def test_search_code_passes_chunk_tier_to_store() -> None:
    search_code = _tool("search_code")
    store = AsyncMock()
    store.search.return_value = []

    with (
        patch("server.tools.search.get_embedding_provider") as mock_embedder,
        patch("server.tools.search.get_sparse_embedding_provider") as mock_sparse,
        patch("server.tools.search.get_store", return_value=store),
    ):
        mock_embedder.return_value.embed_query = AsyncMock(return_value=[0.1])
        mock_sparse.return_value.embed_query = AsyncMock(return_value={})
        await search_code("find the order service", chunk_tier="method")

    store.search.assert_awaited_once_with(
        dense_vector=[0.1],
        sparse_vector={},
        limit=10,
        service=None,
        chunk_tier="method",
    )


async def test_find_symbol_passes_chunk_tier_to_store() -> None:
    find_symbol = _tool("find_symbol")
    store = AsyncMock()
    store.find_by_name.return_value = []

    with patch("server.tools.search.get_store", return_value=store):
        await find_symbol("OrderService", chunk_tier="class")

    store.find_by_name.assert_awaited_once_with(
        name="OrderService",
        symbol_type=None,
        service=None,
        chunk_tier="class",
        exact=False,
    )


async def test_find_symbol_reports_no_match(call_state: dict) -> None:
    find_symbol = _tool("find_symbol")
    store = AsyncMock()
    store.find_by_name.return_value = []

    with patch("server.tools.search.get_store", return_value=store):
        result = await find_symbol("Nope")

    assert result == "No symbol found matching `Nope`."
    assert call_state == {"results": 0, "outcome": "empty"}


async def test_find_symbol_formats_match_with_parent() -> None:
    find_symbol = _tool("find_symbol")
    hit = StubHit(
        payload={
            "symbol_name": "placeOrder",
            "symbol_type": "method",
            "file_path": "orders/OrderService.java",
            "start_line": 5,
            "end_line": 9,
            "service": "orders",
            "package": "com.example.orders",
            "parent_name": "OrderService",
            "language": "java",
            "source": "void placeOrder() {}",
        }
    )
    store = AsyncMock()
    store.find_by_name.return_value = [hit]

    with patch("server.tools.search.get_store", return_value=store):
        result = await find_symbol("placeOrder", exact=True)

    assert "`placeOrder`" in result
    assert "**Parent**: `OrderService`" in result
    store.find_by_name.assert_awaited_once_with(
        name="placeOrder",
        symbol_type=None,
        service=None,
        chunk_tier=None,
        exact=True,
    )


async def test_find_usages_excludes_hits_matching_symbol_itself(
    call_state: dict,
) -> None:
    find_usages = _tool("find_usages")
    self_hit = StubHit(payload={"symbol_name": "OrderService", "source": ""})
    caller_hit = StubHit(
        payload={
            "symbol_name": "placeOrder",
            "file_path": "orders/Controller.java",
            "start_line": 1,
            "service": "orders",
            "source": "OrderService svc = new OrderService();",
            "language": "java",
        }
    )
    store = AsyncMock()
    store.search.return_value = [self_hit, caller_hit]

    with (
        patch("server.tools.search.get_embedding_provider") as mock_embedder,
        patch("server.tools.search.get_sparse_embedding_provider") as mock_sparse,
        patch("server.tools.search.get_store", return_value=store),
    ):
        mock_embedder.return_value.embed_query = AsyncMock(return_value=[0.1])
        mock_sparse.return_value.embed_query = AsyncMock(return_value={})
        result = await find_usages("OrderService")

    assert "Found 1 usage(s)" in result
    assert "Controller.java" in result
    assert "outcome" not in call_state
    assert call_state["results"] > 0


async def test_find_usages_over_fetches_to_absorb_self_match_filtering() -> None:
    find_usages = _tool("find_usages")
    store = AsyncMock()
    store.search.return_value = []

    with (
        patch("server.tools.search.get_embedding_provider") as mock_embedder,
        patch("server.tools.search.get_sparse_embedding_provider") as mock_sparse,
        patch("server.tools.search.get_store", return_value=store),
    ):
        mock_embedder.return_value.embed_query = AsyncMock(return_value=[0.1])
        mock_sparse.return_value.embed_query = AsyncMock(return_value={})
        await find_usages("OrderService", limit=10)

    store.search.assert_awaited_once_with(
        dense_vector=[0.1],
        sparse_vector={},
        limit=10 + USAGE_OVERFETCH,
        service=None,
    )


async def test_find_usages_still_returns_limit_results_when_definition_ranks_first() -> (
    None
):
    # The symbol's own definition is a top hit, but the over-fetch means the
    # caller still gets the full `limit` worth of actual usages.
    find_usages = _tool("find_usages")
    limit = 3
    hits = [StubHit(payload={"symbol_name": "OrderService", "source": ""})] + [
        StubHit(
            payload={
                "symbol_name": f"caller{i}",
                "file_path": f"orders/Caller{i}.java",
                "start_line": i,
                "service": "orders",
                "source": "new OrderService();",
                "language": "java",
            }
        )
        for i in range(limit + USAGE_OVERFETCH - 1)
    ]
    store = AsyncMock()
    store.search.return_value = hits

    with (
        patch("server.tools.search.get_embedding_provider") as mock_embedder,
        patch("server.tools.search.get_sparse_embedding_provider") as mock_sparse,
        patch("server.tools.search.get_store", return_value=store),
    ):
        mock_embedder.return_value.embed_query = AsyncMock(return_value=[0.1])
        mock_sparse.return_value.embed_query = AsyncMock(return_value={})
        result = await find_usages("OrderService", limit=limit)

    assert f"Found {limit} usage(s)" in result
    assert "Caller0.java" in result
    assert f"Caller{limit}.java" not in result


async def test_find_usages_snippet_windows_around_match() -> None:
    find_usages = _tool("find_usages")
    source = ("x" * 150) + "OrderService" + ("y" * 250)
    hit = StubHit(
        payload={
            "symbol_name": "placeOrder",
            "file_path": "orders/Controller.java",
            "start_line": 1,
            "service": "orders",
            "source": source,
            "language": "java",
        }
    )
    store = AsyncMock()
    store.search.return_value = [hit]

    with (
        patch("server.tools.search.get_embedding_provider") as mock_embedder,
        patch("server.tools.search.get_sparse_embedding_provider") as mock_sparse,
        patch("server.tools.search.get_store", return_value=store),
    ):
        mock_embedder.return_value.embed_query = AsyncMock(return_value=[0.1])
        mock_sparse.return_value.embed_query = AsyncMock(return_value={})
        result = await find_usages("OrderService")

    idx = source.find("OrderService")
    expected_snippet = source[idx - 100 : idx + len("OrderService") + 200]
    assert expected_snippet in result


async def test_get_code_context_file_not_in_index(call_state: dict) -> None:
    get_code_context = _tool("get_code_context")
    store = AsyncMock()
    store.get_file_info.return_value = None

    with patch("server.tools.search.get_store", return_value=store):
        result = await get_code_context("orders/Order.java")

    assert result == "File not found in index: `orders/Order.java`"
    assert call_state["outcome"] == "not_found"


async def test_get_code_context_service_removed_from_config(call_state: dict) -> None:
    get_code_context = _tool("get_code_context")
    store = AsyncMock()
    store.get_file_info.return_value = {"service": "orders"}

    with (
        patch("server.tools.search.get_store", return_value=store),
        patch("server.tools.search.get_service_registry", return_value=AsyncMock()),
        patch(
            "server.tools.search.load_effective_services",
            new_callable=AsyncMock,
            return_value=[],
        ),
    ):
        result = await get_code_context("orders/Order.java")

    assert (
        result == "Service `orders` is no longer in config.yaml or the "
        "dynamic service registry."
    )
    assert call_state["outcome"] == "not_found"


async def test_get_code_context_reconstructs_path_with_root_prefix() -> None:
    get_code_context = _tool("get_code_context")
    store = AsyncMock()
    store.get_file_info.return_value = {"service": "orders"}
    store.find_by_name.return_value = []
    svc = ServiceConfig(
        name="orders",
        github_repo="org/orders",
        exclude=[],
        root="services/orders",
    )

    with (
        patch("server.tools.search.get_store", return_value=store),
        patch("server.tools.search.get_service_registry", return_value=AsyncMock()),
        patch(
            "server.tools.search.load_effective_services",
            new_callable=AsyncMock,
            return_value=[svc],
        ),
        patch("server.tools.search.settings") as mock_settings,
        patch(
            "server.indexer.sources.github.GitHubSource.fetch_file",
            new_callable=AsyncMock,
        ) as mock_fetch,
    ):
        mock_settings.github_token = "token"
        mock_fetch.return_value = b"class Order {}"

        await get_code_context("orders/src/Order.java")

    mock_fetch.assert_awaited_once_with(
        "services/orders/src/Order.java", svc.github_ref
    )


async def test_get_code_context_returns_full_file_without_symbol_name(
    call_state: dict,
) -> None:
    get_code_context = _tool("get_code_context")
    store = AsyncMock()
    store.get_file_info.return_value = {"service": "orders"}
    svc = ServiceConfig(name="orders", github_repo="org/orders", exclude=[])

    with (
        patch("server.tools.search.get_store", return_value=store),
        patch("server.tools.search.get_service_registry", return_value=AsyncMock()),
        patch(
            "server.tools.search.load_effective_services",
            new_callable=AsyncMock,
            return_value=[svc],
        ),
        patch("server.tools.search.settings") as mock_settings,
        patch(
            "server.indexer.sources.github.GitHubSource.fetch_file",
            new_callable=AsyncMock,
        ) as mock_fetch,
    ):
        mock_settings.github_token = "token"
        mock_fetch.return_value = b"class Order {}"

        result = await get_code_context("orders/Order.java")

    assert result == "```\nclass Order {}\n```"
    assert "outcome" not in call_state


async def test_get_code_context_github_fetch_error_is_reported(
    call_state: dict,
) -> None:
    get_code_context = _tool("get_code_context")
    store = AsyncMock()
    store.get_file_info.return_value = {"service": "orders"}
    svc = ServiceConfig(name="orders", github_repo="org/orders", exclude=[])

    with (
        patch("server.tools.search.get_store", return_value=store),
        patch("server.tools.search.get_service_registry", return_value=AsyncMock()),
        patch(
            "server.tools.search.load_effective_services",
            new_callable=AsyncMock,
            return_value=[svc],
        ),
        patch("server.tools.search.settings") as mock_settings,
        patch(
            "server.indexer.sources.github.GitHubSource.fetch_file",
            new_callable=AsyncMock,
        ) as mock_fetch,
    ):
        mock_settings.github_token = "token"
        mock_fetch.side_effect = httpx.HTTPError("boom")

        result = await get_code_context("orders/Order.java")

    assert "Failed to fetch `orders/Order.java`" in result
    assert call_state["outcome"] == "upstream_error"


async def test_get_code_context_uses_qdrant_line_numbers_for_symbol() -> None:
    get_code_context = _tool("get_code_context")
    store = AsyncMock()
    store.get_file_info.return_value = {"service": "orders"}
    store.find_by_name.return_value = [
        StubHit(
            payload={
                "file_path": "orders/Order.java",
                "symbol_type": "method",
                "start_line": 2,
                "end_line": 3,
                "language": "java",
            }
        )
    ]
    svc = ServiceConfig(name="orders", github_repo="org/orders", exclude=[])
    content = b"line1\nvoid placeOrder() {\n}\nline4"

    with (
        patch("server.tools.search.get_store", return_value=store),
        patch("server.tools.search.get_service_registry", return_value=AsyncMock()),
        patch(
            "server.tools.search.load_effective_services",
            new_callable=AsyncMock,
            return_value=[svc],
        ),
        patch("server.tools.search.settings") as mock_settings,
        patch(
            "server.indexer.sources.github.GitHubSource.fetch_file",
            new_callable=AsyncMock,
        ) as mock_fetch,
    ):
        mock_settings.github_token = "token"
        mock_fetch.return_value = content

        result = await get_code_context("orders/Order.java", symbol_name="placeOrder")

    assert "at `orders/Order.java`:2-3" in result
    assert "void placeOrder() {\n}" in result


async def test_get_code_context_falls_back_to_text_search_when_symbol_not_in_index() -> (
    None
):
    get_code_context = _tool("get_code_context")
    store = AsyncMock()
    store.get_file_info.return_value = {"service": "orders"}
    store.find_by_name.return_value = []
    svc = ServiceConfig(name="orders", github_repo="org/orders", exclude=[])
    content = b"line1\nvoid placeOrder() {}\nline3"

    with (
        patch("server.tools.search.get_store", return_value=store),
        patch("server.tools.search.get_service_registry", return_value=AsyncMock()),
        patch(
            "server.tools.search.load_effective_services",
            new_callable=AsyncMock,
            return_value=[svc],
        ),
        patch("server.tools.search.settings") as mock_settings,
        patch(
            "server.indexer.sources.github.GitHubSource.fetch_file",
            new_callable=AsyncMock,
        ) as mock_fetch,
    ):
        mock_settings.github_token = "token"
        mock_fetch.return_value = content

        result = await get_code_context("orders/Order.java", symbol_name="placeOrder")

    assert "Found `placeOrder` near line 2" in result


async def test_get_code_context_serves_repeat_calls_from_cache(
    cache_lookups: list[str],
) -> None:
    get_code_context = _tool("get_code_context")
    store = AsyncMock()
    store.get_file_info.return_value = {"service": "orders", "file_hash": "blob1"}
    svc = ServiceConfig(name="orders", github_repo="org/orders", exclude=[])

    with (
        patch("server.tools.search.get_store", return_value=store),
        patch("server.tools.search.get_service_registry", return_value=AsyncMock()),
        patch(
            "server.tools.search.load_effective_services",
            new_callable=AsyncMock,
            return_value=[svc],
        ),
        patch("server.tools.search.settings") as mock_settings,
        patch(
            "server.indexer.sources.github.GitHubSource.fetch_file",
            new_callable=AsyncMock,
        ) as mock_fetch,
    ):
        mock_settings.github_token = "token"
        mock_fetch.return_value = b"class Order {}"

        first = await get_code_context("orders/Order.java")
        second = await get_code_context("orders/Order.java")

    assert first == second == "```\nclass Order {}\n```"
    mock_fetch.assert_awaited_once()
    assert cache_lookups == ["miss", "hit"]


async def test_get_code_context_refetches_when_blob_sha_changed() -> None:
    get_code_context = _tool("get_code_context")
    store = AsyncMock()
    svc = ServiceConfig(name="orders", github_repo="org/orders", exclude=[])

    with (
        patch("server.tools.search.get_store", return_value=store),
        patch("server.tools.search.get_service_registry", return_value=AsyncMock()),
        patch(
            "server.tools.search.load_effective_services",
            new_callable=AsyncMock,
            return_value=[svc],
        ),
        patch("server.tools.search.settings") as mock_settings,
        patch(
            "server.indexer.sources.github.GitHubSource.fetch_file",
            new_callable=AsyncMock,
        ) as mock_fetch,
    ):
        mock_settings.github_token = "token"

        store.get_file_info.return_value = {"service": "orders", "file_hash": "blob1"}
        mock_fetch.return_value = b"class Order {}"
        await get_code_context("orders/Order.java")

        store.get_file_info.return_value = {"service": "orders", "file_hash": "blob2"}
        mock_fetch.return_value = b"class Order { int id; }"
        result = await get_code_context("orders/Order.java")

    assert result == "```\nclass Order { int id; }\n```"
    assert mock_fetch.await_count == 2


async def test_get_code_context_skips_cache_when_file_hash_missing(
    cache_lookups: list[str],
) -> None:
    get_code_context = _tool("get_code_context")
    store = AsyncMock()
    store.get_file_info.return_value = {"service": "orders"}
    svc = ServiceConfig(name="orders", github_repo="org/orders", exclude=[])

    with (
        patch("server.tools.search.get_store", return_value=store),
        patch("server.tools.search.get_service_registry", return_value=AsyncMock()),
        patch(
            "server.tools.search.load_effective_services",
            new_callable=AsyncMock,
            return_value=[svc],
        ),
        patch("server.tools.search.settings") as mock_settings,
        patch(
            "server.indexer.sources.github.GitHubSource.fetch_file",
            new_callable=AsyncMock,
        ) as mock_fetch,
    ):
        mock_settings.github_token = "token"
        mock_fetch.return_value = b"class Order {}"

        await get_code_context("orders/Order.java")
        await get_code_context("orders/Order.java")

    assert mock_fetch.await_count == 2
    assert cache_lookups and set(cache_lookups) == {"bypass"}


async def test_get_code_context_failed_fetch_is_not_cached() -> None:
    get_code_context = _tool("get_code_context")
    store = AsyncMock()
    store.get_file_info.return_value = {"service": "orders", "file_hash": "blob1"}
    svc = ServiceConfig(name="orders", github_repo="org/orders", exclude=[])

    with (
        patch("server.tools.search.get_store", return_value=store),
        patch("server.tools.search.get_service_registry", return_value=AsyncMock()),
        patch(
            "server.tools.search.load_effective_services",
            new_callable=AsyncMock,
            return_value=[svc],
        ),
        patch("server.tools.search.settings") as mock_settings,
        patch(
            "server.indexer.sources.github.GitHubSource.fetch_file",
            new_callable=AsyncMock,
        ) as mock_fetch,
    ):
        mock_settings.github_token = "token"
        mock_fetch.side_effect = [httpx.HTTPError("boom"), b"class Order {}"]

        failed = await get_code_context("orders/Order.java")
        recovered = await get_code_context("orders/Order.java")

    assert "Failed to fetch" in failed
    assert recovered == "```\nclass Order {}\n```"


async def test_get_code_context_symbol_not_found_anywhere(call_state: dict) -> None:
    get_code_context = _tool("get_code_context")
    store = AsyncMock()
    store.get_file_info.return_value = {"service": "orders"}
    store.find_by_name.return_value = []
    svc = ServiceConfig(name="orders", github_repo="org/orders", exclude=[])

    with (
        patch("server.tools.search.get_store", return_value=store),
        patch("server.tools.search.get_service_registry", return_value=AsyncMock()),
        patch(
            "server.tools.search.load_effective_services",
            new_callable=AsyncMock,
            return_value=[svc],
        ),
        patch("server.tools.search.settings") as mock_settings,
        patch(
            "server.indexer.sources.github.GitHubSource.fetch_file",
            new_callable=AsyncMock,
        ) as mock_fetch,
    ):
        mock_settings.github_token = "token"
        mock_fetch.return_value = b"nothing relevant here"

        result = await get_code_context("orders/Order.java", symbol_name="placeOrder")

    assert result == "`placeOrder` not found in `orders/Order.java`."
    assert call_state["outcome"] == "not_found"


@pytest.mark.parametrize("capture", [False, True])
async def test_search_code_wraps_retrieval_in_a_span(
    monkeypatch, otel: OtelRecorder, capture: bool
) -> None:
    monkeypatch.setattr(settings, "telemetry_capture_content", capture)
    search_code = _tool("search_code")
    store = AsyncMock()
    store.search.return_value = []

    with (
        patch("server.tools.search.get_embedding_provider") as mock_embedder,
        patch("server.tools.search.get_sparse_embedding_provider") as mock_sparse,
        patch("server.tools.search.get_store", return_value=store),
    ):
        mock_embedder.return_value.embed_query = AsyncMock(return_value=[0.1])
        mock_sparse.return_value.embed_query = AsyncMock(return_value=None)
        await search_code("where are invoices totalled", limit=7)

    [span] = otel.spans("retrieval")
    assert span.attributes["gen_ai.retrieval.top_k"] == 7
    assert span.attributes["gen_ai.operation.name"] == "retrieval"
    if capture:
        assert span.attributes["gen_ai.retrieval.query.text"] == (
            "where are invoices totalled"
        )
    else:
        assert "gen_ai.retrieval.query.text" not in span.attributes
