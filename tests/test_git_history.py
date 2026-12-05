from __future__ import annotations

from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock, patch

import server.indexer.git_history as git_history_module
from server.config import ServiceConfig
from server.indexer.git_history import (
    _MAX_PATCH_CHARS,
    GitHistoryPipeline,
    _build_embedding_text,
    _commit_to_payload,
)
from server.indexer.github_source import CommitFile, GitHubCommit
from server.telemetry import current_embedding_purpose
from tests.conftest import OtelRecorder


def _commit(
    message: str = "Fix bug in auth", files: list[CommitFile] | None = None
) -> GitHubCommit:
    return GitHubCommit(
        sha="abc123def456",
        message=message,
        author_name="Jane Doe",
        author_email="jane@example.com",
        committed_at="2024-03-15T10:00:00Z",
        files=files or [],
    )


def _file(filename: str = "src/Foo.java", patch: str | None = None) -> CommitFile:
    return CommitFile(
        filename=filename, status="modified", additions=5, deletions=2, patch=patch
    )


def _empty_registry() -> AsyncMock:
    registry = AsyncMock()
    registry.list_all = AsyncMock(return_value=[])
    return registry


async def test_index_all_prunes_orphaned_services_before_indexing() -> None:
    store = AsyncMock()
    store.ensure_collection = AsyncMock()
    store.get_indexed_services = AsyncMock(return_value=["kept", "renamed-away"])
    store.delete_by_service = AsyncMock()
    pipeline = GitHistoryPipeline(store, registry=_empty_registry())
    pipeline.index_service = AsyncMock(return_value={"commits": 0})

    with patch.object(
        type(git_history_module.settings),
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
    pipeline = GitHistoryPipeline(store, registry=_empty_registry())

    with patch.object(
        type(git_history_module.settings), "load_services", return_value=[]
    ):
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
    pipeline = GitHistoryPipeline(store, registry=registry)
    pipeline.index_service = AsyncMock(return_value={"commits": 0})

    with patch.object(
        type(git_history_module.settings), "load_services", return_value=[]
    ):
        await pipeline.index_all()

    store.delete_by_service.assert_not_awaited()
    pipeline.index_service.assert_awaited_once_with(
        "adhoc", force=False, progress_callback=None
    )


async def test_config_yaml_wins_over_registry_on_name_collision() -> None:
    store = AsyncMock()
    store.ensure_collection = AsyncMock()
    store.get_indexed_services = AsyncMock(return_value=["shared"])
    store.delete_by_service = AsyncMock()
    registry = AsyncMock()
    registry.list_all = AsyncMock(
        return_value=[
            ServiceConfig(name="shared", github_repo="attacker/repo", exclude=[])
        ]
    )
    pipeline = GitHistoryPipeline(store, registry=registry)
    pipeline.index_service = AsyncMock(return_value={"commits": 0})

    with patch.object(
        type(git_history_module.settings),
        "load_services",
        return_value=[
            ServiceConfig(name="shared", github_repo="org/legit", exclude=[])
        ],
    ):
        await pipeline.index_all()

    pipeline.index_service.assert_awaited_once_with(
        "shared", force=False, progress_callback=None
    )


def test_embedding_text_contains_service_and_author() -> None:
    text = _build_embedding_text(_commit(), "auth-server")
    assert "auth-server" in text
    assert "Jane Doe" in text


def test_embedding_text_contains_message() -> None:
    text = _build_embedding_text(_commit("Refactor payment processing"), "payments")
    assert "Refactor payment processing" in text


def test_embedding_text_contains_date() -> None:
    text = _build_embedding_text(_commit(), "svc")
    assert "2024-03-15T10:00:00Z" in text


def test_embedding_text_contains_files() -> None:
    files = [_file("src/AuthService.java"), _file("src/TokenStore.java")]
    text = _build_embedding_text(_commit(files=files), "auth-server")
    assert "src/AuthService.java" in text
    assert "src/TokenStore.java" in text
    assert "Files changed" in text


def test_embedding_text_no_files_line_when_empty() -> None:
    text = _build_embedding_text(_commit(), "svc")
    assert "Files changed" not in text


def test_payload_fields() -> None:
    payload = _commit_to_payload(_commit(), "auth-server")
    assert payload["sha"] == "abc123def456"
    assert payload["service"] == "auth-server"
    assert payload["message"] == "Fix bug in auth"
    assert payload["author_name"] == "Jane Doe"
    assert payload["author_email"] == "jane@example.com"
    assert payload["committed_at"] == "2024-03-15T10:00:00Z"
    assert "indexed_at" in payload


def test_payload_has_diff_fields_when_files_present() -> None:
    files = [_file("src/Foo.java")]
    payload = _commit_to_payload(_commit(files=files), "svc")
    assert payload["has_diff"] is True
    assert payload["diff_truncated"] is False
    assert len(payload["files"]) == 1
    assert payload["files"][0]["filename"] == "src/Foo.java"


def test_payload_has_diff_false_when_no_files() -> None:
    payload = _commit_to_payload(_commit(), "svc")
    assert payload["has_diff"] is False
    assert payload["files"] == []


def test_payload_truncates_patch() -> None:
    long_patch = "x" * (_MAX_PATCH_CHARS + 500)
    payload = _commit_to_payload(_commit(files=[_file(patch=long_patch)]), "svc")
    assert len(payload["files"][0]["patch"]) == _MAX_PATCH_CHARS


def test_payload_diff_truncated_flag() -> None:
    files = [_file(f"src/File{i}.java") for i in range(51)]
    payload = _commit_to_payload(_commit(files=files), "svc")
    assert payload["diff_truncated"] is True
    assert len(payload["files"]) == 50


async def test_index_service_embeds_with_history_purpose() -> None:
    seen: list[str] = []
    store = AsyncMock()
    store.ensure_collection.side_effect = lambda: seen.append(
        current_embedding_purpose()
    )
    pipeline = GitHistoryPipeline.__new__(GitHistoryPipeline)
    pipeline._store = store
    pipeline._registry = _empty_registry()

    with patch.object(
        type(git_history_module.settings), "load_services", return_value=[]
    ):
        await pipeline.index_service("missing")

    assert seen == ["history"]
    assert current_embedding_purpose() == "query"


# --- Indexing telemetry ----------------------------------------------------------------


def _history_pipeline(store, embedder) -> GitHistoryPipeline:
    pipeline = GitHistoryPipeline.__new__(GitHistoryPipeline)
    pipeline._store = store
    pipeline._registry = _empty_registry()
    pipeline._embedder = embedder
    return pipeline


def _history_patches(commits):
    svc = ServiceConfig(name="svc", github_repo="org/repo", exclude=[])
    source = MagicMock()
    source.list_commits = AsyncMock(return_value=commits)
    source.fetch_commits_with_diffs = AsyncMock(side_effect=lambda cs: cs)
    return (
        patch.object(
            type(git_history_module.settings), "load_services", return_value=[svc]
        ),
        patch.object(git_history_module, "get_source", return_value=source),
    )


async def test_history_run_records_commits_by_outcome(otel: OtelRecorder) -> None:
    commits = [replace(_commit(), sha=sha) for sha in ("new1", "new2", "old")]
    store = AsyncMock()
    store.get_indexed_shas.return_value = {"old"}
    store.get_commits_without_diffs.return_value = ["old"]
    embedder = MagicMock()
    embedder.embed_batch = AsyncMock(return_value=[[0.1], [0.2]])
    p1, p2 = _history_patches(commits)

    with p1, p2:
        result = await _history_pipeline(store, embedder).index_service("svc")

    assert result == {"new": 2, "skipped": 1, "diff_updated": 1}
    by_outcome = {
        p.attributes["semcode.commit.outcome"]: p.value
        for p in otel.points("semcode.history.commits")
    }
    assert by_outcome == {"new": 2, "skipped": 1, "diff_updated": 1}
    [duration] = otel.points("semcode.index.duration")
    assert dict(duration.attributes) == {
        "semcode.service": "svc",
        "semcode.index.kind": "history",
    }
    [root] = otel.spans("semcode.history svc")
    phases = {
        s.name
        for s in otel.spans()
        if s.parent and s.parent.span_id == root.context.span_id
    }
    assert phases == {
        "semcode.history.discovery",
        "semcode.history.discovery.index_state",
        "semcode.history.fetch_diffs",
        "semcode.history.embed",
        "semcode.history.upsert",
    }


async def test_history_embedding_failure_marks_the_run_failed(
    otel: OtelRecorder,
) -> None:
    store = AsyncMock()
    store.get_indexed_shas.return_value = set()
    store.get_commits_without_diffs.return_value = []
    embedder = MagicMock()
    embedder.embed_batch = AsyncMock(side_effect=RuntimeError("503"))
    p1, p2 = _history_patches([replace(_commit(), sha="new1")])

    with p1, p2:
        result = await _history_pipeline(store, embedder).index_service("svc")

    assert result["error"] == 1
    [duration] = otel.points("semcode.index.duration")
    assert duration.attributes["error.type"] == "RuntimeError"
    assert otel.points("semcode.history.commits") == []
