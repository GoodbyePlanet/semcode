from __future__ import annotations

import asyncio
import logging
from unittest.mock import AsyncMock, patch

import pytest

import server.indexer.pipeline as pipeline_module
from server.config import ServiceConfig
from server.indexer.github_source import GitHubFile
from server.indexer.pipeline import (
    IndexPipeline,
    _build_bm25_text,
    _build_embedding_text,
    _symbol_to_payload,
)
from server.indexer.sources.github import GitHubSource
from server.parser.base import CodeSymbol, ParseError
from server.store.qdrant import SYMBOL_TOKENS_FIELD
from server.telemetry import current_embedding_purpose
from tests.conftest import OtelRecorder

_TRUNCATION_MARKER = "// ... (truncated)"


class _StubEmbedder:
    dimensions = 1

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        return [[0.0]] * len(texts)


def _make_pipeline(store, registry=None) -> IndexPipeline:
    pipeline = IndexPipeline.__new__(IndexPipeline)
    pipeline._store = store
    pipeline._embedder = _StubEmbedder()
    pipeline._sparse_embedder = _StubEmbedder()
    if registry is None:
        registry = AsyncMock()
        registry.list_all = AsyncMock(return_value=[])
    pipeline._registry = registry
    return pipeline


def _sym_with_source(source: str, docstring: str = "") -> CodeSymbol:
    return CodeSymbol(
        name="fn",
        symbol_type="function",
        language="python",
        source=source,
        file_path="svc/mod.py",
        start_line=1,
        end_line=1,
        docstring=docstring,
    )


def _sym(docstring: str) -> CodeSymbol:
    return CodeSymbol(
        name="fn",
        symbol_type="function",
        language="python",
        source="def fn(): pass",
        file_path="svc/mod.py",
        start_line=1,
        end_line=1,
        docstring=docstring,
    )


def test_payload_carries_tokenized_symbol_name() -> None:
    """find_symbol's full-text index matches against the split subwords, so the
    payload must carry both the original identifier and its parts."""
    sym = CodeSymbol(
        name="placeOrderRequest",
        symbol_type="function",
        language="java",
        source="void placeOrderRequest() {}",
        file_path="svc/Order.java",
        start_line=1,
        end_line=1,
    )

    payload = _symbol_to_payload(sym, "billing", "hash")

    tokens = payload[SYMBOL_TOKENS_FIELD].lower().split()
    assert "placeorderrequest" in tokens
    assert {"place", "order", "request"} <= set(tokens)
    # Suffix joins, so a subword-boundary query ("orderReq") is an index hit
    # rather than falling through to the client-side scan.
    assert {"orderrequest", "request"} <= set(tokens)


async def test_index_all_prunes_orphaned_services_before_indexing() -> None:
    store = AsyncMock()
    store.ensure_collection = AsyncMock()
    store.get_indexed_services = AsyncMock(return_value=["kept", "renamed-away"])
    store.delete_by_service = AsyncMock()
    pipeline = _make_pipeline(store)
    pipeline.index_service = AsyncMock(
        return_value={"files": 1, "chunks": 1, "skipped": 0}
    )

    with patch.object(
        type(pipeline_module.settings),
        "load_services",
        return_value=[ServiceConfig(name="kept", github_repo="org/kept", exclude=[])],
    ):
        await pipeline.index_all()

    store.delete_by_service.assert_awaited_once_with("renamed-away")
    pipeline.index_service.assert_awaited_once_with(
        "kept", force=False, progress_callback=None
    )


async def test_index_all_skips_prune_when_no_services_configured() -> None:
    store = AsyncMock()
    store.ensure_collection = AsyncMock()
    store.get_indexed_services = AsyncMock(return_value=["kept"])
    store.delete_by_service = AsyncMock()
    pipeline = _make_pipeline(store)

    with patch.object(type(pipeline_module.settings), "load_services", return_value=[]):
        await pipeline.index_all()

    store.delete_by_service.assert_not_awaited()


async def test_index_all_includes_registry_only_service() -> None:
    store = AsyncMock()
    store.ensure_collection = AsyncMock()
    store.get_indexed_services = AsyncMock(return_value=["adhoc"])
    store.delete_by_service = AsyncMock()
    registry = AsyncMock()
    registry.list_all = AsyncMock(
        return_value=[ServiceConfig(name="adhoc", github_repo="org/adhoc", exclude=[])]
    )
    pipeline = _make_pipeline(store, registry=registry)
    pipeline.index_service = AsyncMock(
        return_value={"files": 1, "chunks": 1, "skipped": 0}
    )

    with patch.object(type(pipeline_module.settings), "load_services", return_value=[]):
        await pipeline.index_all()

    store.delete_by_service.assert_not_awaited()
    pipeline.index_service.assert_awaited_once_with(
        "adhoc", force=False, progress_callback=None
    )


async def test_index_service_resolves_registry_only_service() -> None:
    store = AsyncMock()
    store.ensure_collection = AsyncMock()
    store.get_indexed_file_hashes = AsyncMock(return_value={})
    registry = AsyncMock()
    registry.list_all = AsyncMock(
        return_value=[ServiceConfig(name="adhoc", github_repo="org/adhoc", exclude=[])]
    )
    pipeline = _make_pipeline(store, registry=registry)

    with (
        patch.object(type(pipeline_module.settings), "load_services", return_value=[]),
        patch.object(GitHubSource, "list_files", AsyncMock(return_value=[])),
    ):
        result = await pipeline.index_service("adhoc")

    assert result == {"files": 0, "chunks": 0, "skipped": 0, "failed": 0}


def test_python_triple_double_quote_stripped() -> None:
    text = _build_embedding_text(_sym('"""Hello world"""'), "svc")
    assert "Hello world" in text
    assert '"""' not in text


def test_python_triple_single_quote_stripped() -> None:
    text = _build_embedding_text(_sym("'''Important note'''"), "svc")
    assert "Important note" in text
    assert "'''" not in text


def test_jsdoc_delimiters_stripped() -> None:
    text = _build_embedding_text(_sym("/** Does something */"), "svc")
    assert "Does something" in text
    assert "/**" not in text
    assert "*/" not in text


def test_docstring_content_not_mangled() -> None:
    text = _build_embedding_text(_sym('"""important content"""'), "svc")
    assert "important content" in text


def test_bm25_text_contains_signature_and_source() -> None:
    sym = CodeSymbol(
        name="placeOrder",
        symbol_type="method",
        language="java",
        source="void placeOrder(PlaceOrderRequest req) {}",
        file_path="svc/Order.java",
        start_line=10,
        end_line=12,
        signature="void placeOrder(PlaceOrderRequest req)",
        docstring="Places an order.",
    )
    text = _build_bm25_text(sym)
    assert "void placeOrder(PlaceOrderRequest req)" in text
    assert "Places an order." in text
    assert "void placeOrder(PlaceOrderRequest req) {}" in text


def test_bm25_text_includes_name_package_annotations_and_http_route() -> None:
    sym = CodeSymbol(
        name="placeOrder",
        symbol_type="method",
        language="java",
        source="void placeOrder(PlaceOrderRequest req) {}",
        file_path="svc/OrderController.java",
        start_line=10,
        end_line=12,
        package="com.example.orders",
        annotations=["RestController", "PostMapping"],
        signature="void placeOrder(PlaceOrderRequest req)",
        docstring="Places an order.",
        extras={"http_method": "POST", "http_route": "/orders"},
    )
    text = _build_bm25_text(sym)
    assert "placeOrder" in text
    assert "com.example.orders" in text
    assert "@RestController" in text
    assert "@PostMapping" in text
    assert "POST /orders" in text


def test_bm25_text_annotation_already_prefixed_not_double_prefixed() -> None:
    sym = CodeSymbol(
        name="placeOrder",
        symbol_type="method",
        language="java",
        source="void placeOrder() {}",
        file_path="svc/Order.java",
        start_line=1,
        end_line=1,
        annotations=["@Deprecated"],
    )
    text = _build_bm25_text(sym)
    assert "@@Deprecated" not in text
    assert "@Deprecated" in text


def test_bm25_text_excludes_preamble() -> None:
    sym = CodeSymbol(
        name="placeOrder",
        symbol_type="method",
        language="java",
        source="void placeOrder() {}",
        file_path="svc/Order.java",
        start_line=1,
        end_line=3,
    )
    bm25 = _build_bm25_text(sym)
    dense = _build_embedding_text(sym, "orders-service")
    assert "Java method" in dense
    assert "Java method" not in bm25


def test_small_source_not_truncated(caplog) -> None:
    sym = _sym_with_source("def fn(): return 1")
    with caplog.at_level(logging.WARNING):
        text = _build_embedding_text(sym, "svc", max_chars=6000)
    assert _TRUNCATION_MARKER not in text
    assert "def fn(): return 1" in text
    assert not caplog.records


def test_oversized_source_truncated_and_logged(caplog) -> None:
    sym = _sym_with_source("x" * 10_000)
    with caplog.at_level(logging.WARNING):
        text = _build_embedding_text(sym, "svc", max_chars=6000)
    assert _TRUNCATION_MARKER in text
    # Whole text is bounded by max_chars (plus the short marker), not just the source.
    assert len(text) <= 6000 + len(_TRUNCATION_MARKER) + 1
    assert any("Truncating embedding source" in r.message for r in caplog.records)


def test_preamble_counts_against_budget() -> None:
    # Same source and max_chars, but a long preamble (docstring, capped at 300 chars)
    # eats into the budget, tipping a source that fits bare over the limit.
    source = "y" * 5_800
    bare = _build_embedding_text(_sym_with_source(source), "svc", max_chars=6000)
    with_preamble = _build_embedding_text(
        _sym_with_source(source, docstring="d" * 300), "svc", max_chars=6000
    )
    assert _TRUNCATION_MARKER not in bare
    assert _TRUNCATION_MARKER in with_preamble


def test_max_chars_is_configurable() -> None:
    sym = _sym_with_source("z" * 5_000)
    assert _TRUNCATION_MARKER not in _build_embedding_text(sym, "svc", max_chars=6000)
    assert _TRUNCATION_MARKER in _build_embedding_text(sym, "svc", max_chars=1000)


async def test_parser_failure_preserves_existing_index_entries() -> None:
    svc = ServiceConfig(name="svc", github_repo="org/repo", exclude=[])
    github_file = GitHubFile(rel_path="broken.py", blob_sha="sha1")

    store = AsyncMock()
    store.get_indexed_file_hashes.return_value = {"svc/broken.py": "old-sha"}

    pipeline = _make_pipeline(store)

    with (
        patch.object(
            type(pipeline_module.settings), "load_services", return_value=[svc]
        ),
        patch.object(GitHubSource, "list_files", AsyncMock(return_value=[github_file])),
        patch.object(GitHubSource, "fetch_blob", AsyncMock(return_value=b"garbage")),
        patch.object(
            pipeline_module, "parse_file", side_effect=ParseError("svc/broken.py")
        ),
    ):
        result = await pipeline.index_service("svc", force=True)

    store.delete_by_file.assert_not_called()
    store.upsert_chunks.assert_not_called()
    assert result["files"] == 0


async def test_unchanged_file_is_skipped_without_fetching_content() -> None:
    svc = ServiceConfig(name="svc", github_repo="org/repo", exclude=[])
    github_file = GitHubFile(rel_path="unchanged.py", blob_sha="same-sha")

    store = AsyncMock()
    store.get_indexed_file_hashes.return_value = {"svc/unchanged.py": "same-sha"}

    pipeline = _make_pipeline(store)

    with (
        patch.object(
            type(pipeline_module.settings), "load_services", return_value=[svc]
        ),
        patch.object(GitHubSource, "list_files", AsyncMock(return_value=[github_file])),
        patch.object(GitHubSource, "fetch_blob", AsyncMock()) as mock_fetch,
    ):
        result = await pipeline.index_service("svc", force=False)

    mock_fetch.assert_not_called()
    store.delete_by_file.assert_not_called()
    assert result == {"files": 0, "chunks": 0, "skipped": 1, "failed": 0}


async def test_force_reindexes_even_when_hash_unchanged() -> None:
    svc = ServiceConfig(name="svc", github_repo="org/repo", exclude=[])
    github_file = GitHubFile(rel_path="unchanged.py", blob_sha="same-sha")
    symbol = CodeSymbol(
        name="fn",
        symbol_type="function",
        language="python",
        source="def fn(): pass",
        file_path="svc/unchanged.py",
        start_line=1,
        end_line=1,
    )

    store = AsyncMock()
    store.get_indexed_file_hashes.return_value = {"svc/unchanged.py": "same-sha"}
    store.get_point_ids_by_file.return_value = {"old-id"}
    store.upsert_chunks.return_value = ["new-id"]

    pipeline = _make_pipeline(store)

    with (
        patch.object(
            type(pipeline_module.settings), "load_services", return_value=[svc]
        ),
        patch.object(GitHubSource, "list_files", AsyncMock(return_value=[github_file])),
        patch.object(
            GitHubSource,
            "fetch_blob",
            AsyncMock(return_value=b"def fn(): pass"),
        ),
        patch.object(pipeline_module, "parse_file", return_value=[symbol]),
    ):
        result = await pipeline.index_service("svc", force=True)

    store.upsert_chunks.assert_called_once()
    store.delete_by_ids.assert_called_once_with(["old-id"])
    assert result == {"files": 1, "chunks": 1, "skipped": 0, "failed": 0}


async def test_stale_index_entries_removed_when_file_no_longer_in_repo() -> None:
    svc = ServiceConfig(name="svc", github_repo="org/repo", exclude=[])

    store = AsyncMock()
    store.get_indexed_file_hashes.return_value = {
        "svc/deleted.py": "old-sha",
        "svc/still-there.py": "sha",
    }

    pipeline = _make_pipeline(store)

    with (
        patch.object(
            type(pipeline_module.settings), "load_services", return_value=[svc]
        ),
        patch.object(
            GitHubSource,
            "list_files",
            AsyncMock(
                return_value=[GitHubFile(rel_path="still-there.py", blob_sha="sha")]
            ),
        ),
    ):
        result = await pipeline.index_service("svc", force=False)

    store.delete_by_file.assert_called_once_with("svc", "svc/deleted.py")
    assert result["skipped"] == 1


async def test_file_with_no_symbols_deletes_stale_entries_and_skips_upsert() -> None:
    svc = ServiceConfig(name="svc", github_repo="org/repo", exclude=[])
    github_file = GitHubFile(rel_path="empty.py", blob_sha="sha1")

    store = AsyncMock()
    store.get_indexed_file_hashes.return_value = {}

    pipeline = _make_pipeline(store)

    with (
        patch.object(
            type(pipeline_module.settings), "load_services", return_value=[svc]
        ),
        patch.object(GitHubSource, "list_files", AsyncMock(return_value=[github_file])),
        patch.object(GitHubSource, "fetch_blob", AsyncMock(return_value=b"")),
        patch.object(pipeline_module, "parse_file", return_value=[]),
    ):
        result = await pipeline.index_service("svc", force=True)

    store.delete_by_file.assert_called_once_with("svc", "svc/empty.py")
    store.upsert_chunks.assert_not_called()
    assert result["files"] == 0


async def test_embedding_failure_preserves_existing_index_entries() -> None:
    svc = ServiceConfig(name="svc", github_repo="org/repo", exclude=[])
    github_file = GitHubFile(rel_path="broken.py", blob_sha="sha1")
    symbol = CodeSymbol(
        name="fn",
        symbol_type="function",
        language="python",
        source="def fn(): pass",
        file_path="svc/broken.py",
        start_line=1,
        end_line=1,
    )

    store = AsyncMock()
    store.get_indexed_file_hashes.return_value = {"svc/broken.py": "old-sha"}

    pipeline = _make_pipeline(store)
    pipeline._embedder.embed_batch = AsyncMock(side_effect=RuntimeError("503"))

    with (
        patch.object(
            type(pipeline_module.settings), "load_services", return_value=[svc]
        ),
        patch.object(GitHubSource, "list_files", AsyncMock(return_value=[github_file])),
        patch.object(
            GitHubSource,
            "fetch_blob",
            AsyncMock(return_value=b"def fn(): pass"),
        ),
        patch.object(pipeline_module, "parse_file", return_value=[symbol]),
    ):
        result = await pipeline.index_service("svc", force=True)

    store.delete_by_file.assert_not_called()
    store.upsert_chunks.assert_not_called()
    assert result["files"] == 0


async def test_upsert_called_before_deleting_stale_ids_for_changed_file() -> None:
    """Regression test for GH-69: the file must never have zero indexed symbols
    mid-update, so new/changed symbols are upserted before stale ones are deleted."""
    svc = ServiceConfig(name="svc", github_repo="org/repo", exclude=[])
    github_file = GitHubFile(rel_path="mod.py", blob_sha="new-sha")
    symbol = CodeSymbol(
        name="fn",
        symbol_type="function",
        language="python",
        source="def fn(): pass",
        file_path="svc/mod.py",
        start_line=1,
        end_line=1,
    )

    call_order: list[str] = []
    store = AsyncMock()
    store.get_indexed_file_hashes.return_value = {"svc/mod.py": "old-sha"}
    store.get_point_ids_by_file.return_value = {"old-id"}

    async def _upsert(*a, **k):
        call_order.append("upsert")
        return ["new-id"]

    store.upsert_chunks.side_effect = _upsert
    store.delete_by_ids.side_effect = lambda *a, **k: call_order.append("delete")

    pipeline = _make_pipeline(store)

    with (
        patch.object(
            type(pipeline_module.settings), "load_services", return_value=[svc]
        ),
        patch.object(GitHubSource, "list_files", AsyncMock(return_value=[github_file])),
        patch.object(
            GitHubSource,
            "fetch_blob",
            AsyncMock(return_value=b"def fn(): pass"),
        ),
        patch.object(pipeline_module, "parse_file", return_value=[symbol]),
    ):
        await pipeline.index_service("svc", force=False)

    assert call_order == ["upsert", "delete"]
    store.delete_by_ids.assert_called_once_with(["old-id"])


async def test_unknown_service_returns_error_without_touching_github() -> None:
    pipeline = _make_pipeline(AsyncMock())

    with patch.object(type(pipeline_module.settings), "load_services", return_value=[]):
        result = await pipeline.index_service("missing")

    assert result == {"error": 1, "files": 0, "chunks": 0}


async def test_concurrent_index_service_calls_for_same_service_are_serialized() -> None:
    """Regression test for GH-69: overlapping reindex requests for the same
    service must not run concurrently and race each other's store writes."""
    import asyncio

    svc = ServiceConfig(name="concurrent-svc", github_repo="org/repo", exclude=[])
    store = AsyncMock()
    store.get_indexed_file_hashes.return_value = {}

    active = 0
    max_active = 0

    async def _list_github_files(*a, **k):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.01)
        active -= 1
        return []

    pipeline = _make_pipeline(store)

    with (
        patch.object(
            type(pipeline_module.settings), "load_services", return_value=[svc]
        ),
        patch.object(GitHubSource, "list_files", _list_github_files),
    ):
        await asyncio.gather(
            pipeline.index_service("concurrent-svc"),
            pipeline.index_service("concurrent-svc"),
        )

    assert max_active == 1


class _RecordingEmbedder:
    """Returns each text's position in its batch, so vectors are traceable to texts."""

    dimensions = 1

    def __init__(self, batch_size: int | None = None) -> None:
        self.calls: list[list[str]] = []
        if batch_size is not None:
            self.batch_size = batch_size

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return [[float(i)] for i in range(len(texts))]


def _symbols_for(stored_path: str, count: int) -> list[CodeSymbol]:
    # Names are unique across files: _build_embedding_text does not include the
    # file path, so same-named symbols would produce identical embedding texts.
    stem = stored_path.rsplit("/", 1)[-1].removesuffix(".py")
    return [
        CodeSymbol(
            name=f"{stem}_fn{i}",
            symbol_type="function",
            language="python",
            source=f"def {stem}_fn{i}(): pass",
            file_path=stored_path,
            start_line=i + 1,
            end_line=i + 1,
        )
        for i in range(count)
    ]


def _multi_file_patches(svc, files, symbols_by_path, fetch=None):
    """The four module-level patches every index_service test needs."""
    return (
        patch.object(
            type(pipeline_module.settings), "load_services", return_value=[svc]
        ),
        patch.object(GitHubSource, "list_files", AsyncMock(return_value=files)),
        patch.object(
            GitHubSource,
            "fetch_blob",
            fetch or AsyncMock(return_value=b"source"),
        ),
        patch.object(
            pipeline_module,
            "parse_file",
            lambda content, stored_path: symbols_by_path[stored_path],
        ),
    )


async def test_symbols_from_multiple_files_share_one_embedding_call() -> None:
    svc = ServiceConfig(name="svc", github_repo="org/repo", exclude=[])
    files = [GitHubFile(rel_path=f"m{i}.py", blob_sha=f"sha{i}") for i in range(3)]
    symbols_by_path = {
        f"svc/m{i}.py": _symbols_for(f"svc/m{i}.py", 2) for i in range(3)
    }

    store = AsyncMock()
    store.get_indexed_file_hashes.return_value = {}
    store.get_point_ids_by_file.return_value = set()
    store.upsert_chunks.return_value = []

    pipeline = _make_pipeline(store)
    embedder = _RecordingEmbedder()
    pipeline._embedder = embedder

    p1, p2, p3, p4 = _multi_file_patches(svc, files, symbols_by_path)
    with p1, p2, p3, p4:
        result = await pipeline.index_service("svc", force=True)

    # Six symbols across three files, embedded as a single batch...
    assert len(embedder.calls) == 1
    assert len(embedder.calls[0]) == 6
    # ...but still written one file at a time.
    assert store.upsert_chunks.call_count == 3
    assert all(len(call.args[0]) == 2 for call in store.upsert_chunks.call_args_list)
    assert result == {"files": 3, "chunks": 6, "skipped": 0, "failed": 0}


async def test_vectors_are_split_back_to_the_correct_file() -> None:
    svc = ServiceConfig(name="svc", github_repo="org/repo", exclude=[])
    files = [GitHubFile(rel_path=f"m{i}.py", blob_sha=f"sha{i}") for i in range(3)]
    symbols_by_path = {
        f"svc/m{i}.py": _symbols_for(f"svc/m{i}.py", 2) for i in range(3)
    }

    store = AsyncMock()
    store.get_indexed_file_hashes.return_value = {}
    store.get_point_ids_by_file.return_value = set()
    store.upsert_chunks.return_value = []

    pipeline = _make_pipeline(store)
    embedder = _RecordingEmbedder()
    pipeline._embedder = embedder

    p1, p2, p3, p4 = _multi_file_patches(svc, files, symbols_by_path)
    with p1, p2, p3, p4:
        await pipeline.index_service("svc", force=True)

    batch_texts = embedder.calls[0]
    # Every upserted symbol must carry the vector for its own text, whatever
    # order the files completed in.
    for call in store.upsert_chunks.call_args_list:
        payloads, dense_vectors, _sparse = call.args
        for payload, vector in zip(payloads, dense_vectors):
            symbol = next(
                s
                for s in symbols_by_path[payload["file_path"]]
                if s.name == payload["symbol_name"]
            )
            expected = batch_texts.index(_build_embedding_text(symbol, "svc"))
            assert vector == [float(expected)]


async def test_batch_is_cut_at_provider_batch_size() -> None:
    svc = ServiceConfig(name="svc", github_repo="org/repo", exclude=[])
    files = [GitHubFile(rel_path=f"m{i}.py", blob_sha=f"sha{i}") for i in range(3)]
    symbols_by_path = {
        f"svc/m{i}.py": _symbols_for(f"svc/m{i}.py", 1) for i in range(3)
    }

    store = AsyncMock()
    store.get_indexed_file_hashes.return_value = {}
    store.get_point_ids_by_file.return_value = set()
    store.upsert_chunks.return_value = []

    pipeline = _make_pipeline(store)
    embedder = _RecordingEmbedder(batch_size=2)
    pipeline._embedder = embedder

    p1, p2, p3, p4 = _multi_file_patches(svc, files, symbols_by_path)
    with p1, p2, p3, p4:
        result = await pipeline.index_service("svc", force=True)

    assert [len(texts) for texts in embedder.calls] == [2, 1]
    assert result["files"] == 3


async def test_one_bad_file_does_not_drop_the_rest_of_the_batch() -> None:
    svc = ServiceConfig(name="svc", github_repo="org/repo", exclude=[])
    files = [GitHubFile(rel_path=f"m{i}.py", blob_sha=f"sha{i}") for i in range(3)]
    symbols_by_path = {
        f"svc/m{i}.py": _symbols_for(f"svc/m{i}.py", 1) for i in range(3)
    }
    # Only m1's symbol is poisoned.
    symbols_by_path["svc/m1.py"][0].source = "POISON"

    class _PoisonEmbedder(_RecordingEmbedder):
        async def embed_batch(self, texts: list[str]) -> list[list[float]]:
            if any("POISON" in t for t in texts):
                raise RuntimeError("provider rejected input")
            return await super().embed_batch(texts)

    store = AsyncMock()
    store.get_indexed_file_hashes.return_value = {}
    store.get_point_ids_by_file.return_value = set()
    store.upsert_chunks.return_value = []

    pipeline = _make_pipeline(store)
    pipeline._embedder = _PoisonEmbedder()

    p1, p2, p3, p4 = _multi_file_patches(svc, files, symbols_by_path)
    with p1, p2, p3, p4:
        result = await pipeline.index_service("svc", force=True)

    # The batch failed, the per-file retry salvaged the two healthy files.
    written = {
        call.args[0][0]["file_path"] for call in store.upsert_chunks.call_args_list
    }
    assert written == {"svc/m0.py", "svc/m2.py"}
    assert result == {"files": 2, "chunks": 2, "skipped": 0, "failed": 1}
    # The poisoned file keeps whatever was already indexed for it.
    store.delete_by_file.assert_not_called()


async def test_blob_fetches_run_concurrently() -> None:
    svc = ServiceConfig(name="svc", github_repo="org/repo", exclude=[])
    files = [GitHubFile(rel_path=f"m{i}.py", blob_sha=f"sha{i}") for i in range(8)]
    symbols_by_path = {
        f"svc/m{i}.py": _symbols_for(f"svc/m{i}.py", 1) for i in range(8)
    }

    active = 0
    max_active = 0

    async def _fetch(*a, **k):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.01)
        active -= 1
        return b"source"

    store = AsyncMock()
    store.get_indexed_file_hashes.return_value = {}
    store.get_point_ids_by_file.return_value = set()
    store.upsert_chunks.return_value = []

    pipeline = _make_pipeline(store)

    p1, p2, p3, p4 = _multi_file_patches(
        svc, files, symbols_by_path, fetch=AsyncMock(side_effect=_fetch)
    )
    with p1, p2, p3, p4:
        result = await pipeline.index_service("svc", force=True)

    assert 1 < max_active <= pipeline_module._FETCH_CONCURRENCY
    assert result["files"] == 8


async def test_fetch_failure_for_one_file_does_not_block_others() -> None:
    svc = ServiceConfig(name="svc", github_repo="org/repo", exclude=[])
    files = [GitHubFile(rel_path=f"m{i}.py", blob_sha=f"sha{i}") for i in range(2)]
    symbols_by_path = {
        f"svc/m{i}.py": _symbols_for(f"svc/m{i}.py", 1) for i in range(2)
    }

    async def _fetch(blob_sha, client=None):
        if blob_sha == "sha0":
            raise RuntimeError("boom")
        return b"source"

    store = AsyncMock()
    store.get_indexed_file_hashes.return_value = {"svc/m0.py": "old"}
    store.get_point_ids_by_file.return_value = set()
    store.upsert_chunks.return_value = []

    pipeline = _make_pipeline(store)

    p1, p2, p3, p4 = _multi_file_patches(
        svc, files, symbols_by_path, fetch=AsyncMock(side_effect=_fetch)
    )
    with p1, p2, p3, p4:
        result = await pipeline.index_service("svc", force=True)

    assert result == {"files": 1, "chunks": 1, "skipped": 0, "failed": 1}
    store.upsert_chunks.assert_called_once()
    assert store.upsert_chunks.call_args.args[0][0]["file_path"] == "svc/m1.py"
    # The unfetchable file keeps its existing entries.
    store.delete_by_file.assert_not_called()


async def test_empty_symbol_file_in_a_mixed_batch_still_deletes_stale() -> None:
    svc = ServiceConfig(name="svc", github_repo="org/repo", exclude=[])
    files = [
        GitHubFile(rel_path="empty.py", blob_sha="sha0"),
        GitHubFile(rel_path="full.py", blob_sha="sha1"),
    ]
    symbols_by_path = {
        "svc/empty.py": [],
        "svc/full.py": _symbols_for("svc/full.py", 1),
    }

    store = AsyncMock()
    store.get_indexed_file_hashes.return_value = {}
    store.get_point_ids_by_file.return_value = set()
    store.upsert_chunks.return_value = []

    pipeline = _make_pipeline(store)

    p1, p2, p3, p4 = _multi_file_patches(svc, files, symbols_by_path)
    with p1, p2, p3, p4:
        result = await pipeline.index_service("svc", force=True)

    store.delete_by_file.assert_called_once_with("svc", "svc/empty.py")
    store.upsert_chunks.assert_called_once()
    assert result == {"files": 1, "chunks": 1, "skipped": 0, "failed": 0}


async def test_progress_current_is_monotonic_and_reaches_total() -> None:
    svc = ServiceConfig(name="svc", github_repo="org/repo", exclude=[])
    files = [GitHubFile(rel_path=f"m{i}.py", blob_sha=f"sha{i}") for i in range(8)]
    symbols_by_path = {
        f"svc/m{i}.py": _symbols_for(f"svc/m{i}.py", 1) for i in range(8)
    }
    symbols_by_path["svc/m5.py"] = []  # no indexable symbols

    def _parse(content, stored_path):
        if stored_path == "svc/m6.py":
            raise ParseError(stored_path)
        return symbols_by_path[stored_path]

    store = AsyncMock()
    # Two files are unchanged and get skipped without a fetch.
    store.get_indexed_file_hashes.return_value = {
        "svc/m0.py": "sha0",
        "svc/m1.py": "sha1",
    }
    store.get_point_ids_by_file.return_value = set()
    store.upsert_chunks.return_value = []

    pipeline = _make_pipeline(store)
    pipeline._embedder = _RecordingEmbedder(batch_size=2)

    events = []

    async def _callback(event) -> None:
        events.append(event)

    with (
        patch.object(
            type(pipeline_module.settings), "load_services", return_value=[svc]
        ),
        patch.object(GitHubSource, "list_files", AsyncMock(return_value=files)),
        patch.object(GitHubSource, "fetch_blob", AsyncMock(return_value=b"source")),
        patch.object(pipeline_module, "parse_file", _parse),
    ):
        result = await pipeline.index_service(
            "svc", force=False, progress_callback=_callback
        )

    upserting = [e.current for e in events if e.phase == "upserting"]
    # Strictly increasing: never backwards, and no repeated frame at the same count.
    assert upserting == sorted(set(upserting))
    assert all(c <= 8 for c in upserting)
    # Every file is accounted for: 4 indexed + 1 empty + 1 parse failure + 2 skipped.
    assert upserting[-1] == 8
    assert result == {"files": 4, "chunks": 4, "skipped": 2, "failed": 1}


async def test_dense_and_sparse_embeds_overlap() -> None:
    svc = ServiceConfig(name="svc", github_repo="org/repo", exclude=[])
    files = [GitHubFile(rel_path="m.py", blob_sha="sha")]
    symbols_by_path = {"svc/m.py": _symbols_for("svc/m.py", 1)}

    dense_entered = asyncio.Event()
    sparse_entered = asyncio.Event()

    class _GatedDense(_StubEmbedder):
        async def embed_batch(self, texts):
            dense_entered.set()
            await asyncio.wait_for(sparse_entered.wait(), timeout=1)
            return [[0.0]] * len(texts)

    class _GatedSparse(_StubEmbedder):
        async def embed_batch(self, texts):
            sparse_entered.set()
            await asyncio.wait_for(dense_entered.wait(), timeout=1)
            return [[0.0]] * len(texts)

    store = AsyncMock()
    store.get_indexed_file_hashes.return_value = {}
    store.get_point_ids_by_file.return_value = set()
    store.upsert_chunks.return_value = []

    pipeline = _make_pipeline(store)
    pipeline._embedder = _GatedDense()
    pipeline._sparse_embedder = _GatedSparse()

    p1, p2, p3, p4 = _multi_file_patches(svc, files, symbols_by_path)
    with p1, p2, p3, p4:
        # Each side waits for the other to start, so this only completes if the
        # two embeds are in flight together.
        result = await pipeline.index_service("svc", force=True)

    assert result["files"] == 1


async def test_writes_for_different_files_overlap() -> None:
    svc = ServiceConfig(name="svc", github_repo="org/repo", exclude=[])
    files = [GitHubFile(rel_path=f"m{i}.py", blob_sha=f"sha{i}") for i in range(4)]
    symbols_by_path = {
        f"svc/m{i}.py": _symbols_for(f"svc/m{i}.py", 1) for i in range(4)
    }

    active = 0
    max_active = 0

    async def _upsert(payloads, dense, sparse):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.01)
        active -= 1
        return []

    store = AsyncMock()
    store.get_indexed_file_hashes.return_value = {}
    store.get_point_ids_by_file.return_value = set()
    store.upsert_chunks.side_effect = _upsert

    pipeline = _make_pipeline(store)

    p1, p2, p3, p4 = _multi_file_patches(svc, files, symbols_by_path)
    with p1, p2, p3, p4:
        result = await pipeline.index_service("svc", force=True)

    assert 1 < max_active <= pipeline_module._WRITE_CONCURRENCY
    assert result == {"files": 4, "chunks": 4, "skipped": 0, "failed": 0}


async def test_concurrent_writes_keep_upsert_before_delete_per_file() -> None:
    svc = ServiceConfig(name="svc", github_repo="org/repo", exclude=[])
    files = [GitHubFile(rel_path=f"m{i}.py", blob_sha=f"sha{i}") for i in range(4)]
    symbols_by_path = {
        f"svc/m{i}.py": _symbols_for(f"svc/m{i}.py", 1) for i in range(4)
    }

    events: list[tuple[str, str]] = []

    async def _upsert(payloads, dense, sparse):
        path = payloads[0]["file_path"]
        events.append(("upsert", path))
        await asyncio.sleep(0.01)
        return [f"new-{path}"]

    async def _delete_by_ids(ids):
        # Stale ids are namespaced by file, so the path is recoverable.
        for i in ids:
            events.append(("delete", i.removeprefix("old-")))

    store = AsyncMock()
    store.get_indexed_file_hashes.return_value = {}
    store.get_point_ids_by_file.side_effect = lambda service, path: {f"old-{path}"}
    store.upsert_chunks.side_effect = _upsert
    store.delete_by_ids.side_effect = _delete_by_ids

    pipeline = _make_pipeline(store)

    p1, p2, p3, p4 = _multi_file_patches(svc, files, symbols_by_path)
    with p1, p2, p3, p4:
        await pipeline.index_service("svc", force=True)

    # Files may interleave, but within one file the upsert always precedes the
    # delete — the index never has a window with zero symbols for that file.
    for path in symbols_by_path:
        ordered = [action for action, p in events if p == path]
        assert ordered == ["upsert", "delete"], path


async def test_index_service_embeds_with_index_purpose() -> None:
    seen: list[str] = []
    store = AsyncMock()
    store.ensure_collection.side_effect = lambda: seen.append(
        current_embedding_purpose()
    )

    await _make_pipeline(store).index_service("missing")

    assert seen == ["index"]
    assert current_embedding_purpose() == "query"


# --- Indexing telemetry ----------------------------------------------------------------


async def test_index_run_records_files_by_outcome_chunks_and_phases(
    otel: OtelRecorder,
) -> None:
    svc = ServiceConfig(name="svc", github_repo="org/repo", exclude=[])
    files = [GitHubFile(rel_path=f"m{i}.py", blob_sha=f"sha{i}") for i in range(4)]
    symbols_by_path = {
        "svc/m0.py": _symbols_for("svc/m0.py", 2),  # indexed
        "svc/m1.py": _symbols_for("svc/m1.py", 1),  # fetch fails
        "svc/m2.py": [],  # no symbols
        "svc/m3.py": _symbols_for("svc/m3.py", 1),  # unchanged, skipped
    }

    async def _fetch(blob_sha, client=None):
        if blob_sha == "sha1":
            raise RuntimeError("boom")
        return b"source"

    store = AsyncMock()
    store.get_indexed_file_hashes.return_value = {
        "svc/m3.py": "sha3",
        "svc/gone.py": "old",
    }
    store.get_point_ids_by_file.return_value = set()
    store.upsert_chunks.return_value = []
    pipeline = _make_pipeline(store)

    p1, p2, p3, p4 = _multi_file_patches(
        svc, files, symbols_by_path, fetch=AsyncMock(side_effect=_fetch)
    )
    with p1, p2, p3, p4:
        result = await pipeline.index_service("svc")

    assert result == {"files": 1, "chunks": 2, "skipped": 1, "failed": 1}
    files_by_outcome = {
        p.attributes["semcode.file.outcome"]: p.value
        for p in otel.points("semcode.index.files")
    }
    assert files_by_outcome == {"indexed": 1, "skipped": 1, "empty": 1, "failed": 1}
    [chunks] = otel.points("semcode.index.chunks")
    assert (chunks.value, chunks.attributes["semcode.service"]) == (2, "svc")
    [duration] = otel.points("semcode.index.duration")
    assert dict(duration.attributes) == {
        "semcode.service": "svc",
        "semcode.index.kind": "code",
    }

    [root] = otel.spans("semcode.index svc")
    assert root.attributes["semcode.index.files.failed"] == 1
    assert root.attributes["semcode.index.chunks"] == 2
    phases = {
        s.name
        for s in otel.spans()
        if s.parent and s.parent.span_id == root.context.span_id
    }
    assert phases == {
        "semcode.index.discovery",
        "semcode.index.discovery.index_state",
        "semcode.index.fetch_parse",
        "semcode.index.embed",
        "semcode.index.upsert",
        "semcode.index.cleanup",
    }


async def test_index_run_that_raises_records_error_type(otel: OtelRecorder) -> None:
    svc = ServiceConfig(name="svc", github_repo="org/repo", exclude=[])
    files = [GitHubFile(rel_path="m0.py", blob_sha="sha0")]
    store = AsyncMock()
    store.get_indexed_file_hashes.return_value = {}
    store.get_point_ids_by_file.return_value = set()
    store.upsert_chunks.side_effect = RuntimeError("qdrant down")
    pipeline = _make_pipeline(store)

    p1, p2, p3, p4 = _multi_file_patches(
        svc, files, {"svc/m0.py": _symbols_for("svc/m0.py", 1)}
    )
    with p1, p2, p3, p4, pytest.raises(RuntimeError):
        await pipeline.index_service("svc")

    [duration] = otel.points("semcode.index.duration")
    assert duration.attributes["error.type"] == "RuntimeError"
    assert otel.points("semcode.index.files") == []
    [root] = otel.spans("semcode.index svc")
    assert root.status.status_code.name == "ERROR"


async def test_unknown_service_records_no_index_run(otel: OtelRecorder) -> None:
    store = AsyncMock()

    with patch.object(type(pipeline_module.settings), "load_services", return_value=[]):
        await _make_pipeline(store).index_service("missing")

    assert otel.points("semcode.index.duration") == []
    assert otel.spans() == []
