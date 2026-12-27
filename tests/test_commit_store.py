from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock

import pytest

import server.store.qdrant.commits as commit_store_module
from server.store.common import WRITE_CONCURRENCY
from server.store.qdrant import QdrantCommitStore


class _TrackingClient:
    """Records Qdrant write calls and the peak number in flight."""

    def __init__(self) -> None:
        self.upserts: list[list[Any]] = []
        self.set_payloads = 0
        self._active = 0
        self.max_active = 0

    async def _enter(self) -> None:
        self._active += 1
        self.max_active = max(self.max_active, self._active)
        await asyncio.sleep(0.001)
        self._active -= 1

    async def upsert(self, collection_name: str, points: list[Any]) -> None:
        self.upserts.append(points)
        await self._enter()

    async def set_payload(self, **_: Any) -> None:
        self.set_payloads += 1
        await self._enter()


def _store(client: Any) -> QdrantCommitStore:
    store = QdrantCommitStore.__new__(QdrantCommitStore)
    store._client = client
    store._collection = "git_commits"
    return store


def _payloads(n: int) -> list[dict[str, Any]]:
    return [{"sha": f"sha{i}", "files": [], "has_diff": False} for i in range(n)]


async def test_upsert_commits_chunks_and_bounds_concurrency() -> None:
    client = _TrackingClient()
    n = commit_store_module._UPSERT_CHUNK_SIZE * 2 + 44

    await _store(client).upsert_commits("svc", _payloads(n), [[0.1]] * n)

    assert [len(c) for c in client.upserts] == [
        commit_store_module._UPSERT_CHUNK_SIZE,
        commit_store_module._UPSERT_CHUNK_SIZE,
        44,
    ]
    assert {p.payload["sha"] for c in client.upserts for p in c} == {
        f"sha{i}" for i in range(n)
    }
    assert client.max_active <= WRITE_CONCURRENCY


async def test_upsert_commits_with_nothing_makes_no_request() -> None:
    client = AsyncMock()

    await _store(client).upsert_commits("svc", [], [])

    client.upsert.assert_not_awaited()


async def test_upsert_commits_rejects_vector_count_mismatch() -> None:
    with pytest.raises(ValueError, match="mismatch"):
        await _store(AsyncMock()).upsert_commits("svc", _payloads(2), [[0.1]])


async def test_update_commit_diffs_bounds_concurrency() -> None:
    client = _TrackingClient()

    await _store(client).update_commit_diffs("svc", _payloads(20))

    assert client.set_payloads == 20
    assert 1 < client.max_active <= WRITE_CONCURRENCY
