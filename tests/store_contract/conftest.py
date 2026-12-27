"""Runs the contract tests once per vector store backend.

A backend is tested only when its `TEST_*` variable points at a server; otherwise its
tests are skipped, so a plain `uv run pytest` needs no Docker. To cover a new backend,
add an entry to `_BACKENDS`.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from unittest.mock import AsyncMock

import pytest
from pydantic import SecretStr

from server.config import settings
from server.store.base import Stores
from server.store.factory import build_stores
from tests.store_contract.helpers import DIMENSIONS


@asynccontextmanager
async def _qdrant(url: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Stores]:
    # Random names keep tests apart and away from any real index on the server.
    prefix = f"contract_{uuid.uuid4().hex}"
    collections = [f"{prefix}_{kind}" for kind in ("symbols", "commits", "registry")]
    monkeypatch.setattr(settings, "vector_store", "qdrant")
    monkeypatch.setattr(settings, "qdrant_url", url)
    monkeypatch.setattr(settings, "qdrant_api_key", None)
    monkeypatch.setattr(settings, "symbols_collection", collections[0])
    monkeypatch.setattr(settings, "commits_collection", collections[1])
    monkeypatch.setattr("server.store.qdrant.registry._COLLECTION", collections[2])

    stores = build_stores(DIMENSIONS)
    try:
        yield stores
    finally:
        for name in collections:
            await stores.symbols._client.delete_collection(name)
        await stores.close()


@asynccontextmanager
async def _pgvector(dsn: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Stores]:
    import asyncpg

    # A schema per test isolates every table, including the fixed registry one.
    schema = f"contract_{uuid.uuid4().hex}"
    admin = await asyncpg.connect(dsn)
    # Outside the test's schema, or dropping that would drop the extensions too.
    for extension in ("vector", "pg_trgm"):
        await admin.execute(
            f"CREATE EXTENSION IF NOT EXISTS {extension} WITH SCHEMA public"
        )
    await admin.execute(f"CREATE SCHEMA {schema}")
    separator = "&" if "?" in dsn else "?"
    scoped = f"{dsn}{separator}search_path={schema},public"
    monkeypatch.setattr(settings, "vector_store", "pgvector")
    monkeypatch.setattr(settings, "pgvector_dsn", SecretStr(scoped))

    stores = build_stores(DIMENSIONS)
    try:
        yield stores
    finally:
        await stores.close()
        await admin.execute(f"DROP SCHEMA {schema} CASCADE")
        await admin.close()


# Creating a Milvus collection takes seconds, so its tests share a set per run and empty
# it in between.
_MILVUS_PREFIX = f"contract_{uuid.uuid4().hex}"


@asynccontextmanager
async def _milvus(uri: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Stores]:
    names = [f"{_MILVUS_PREFIX}_{kind}" for kind in ("symbols", "commits", "registry")]
    monkeypatch.setattr(settings, "vector_store", "milvus")
    monkeypatch.setattr(settings, "milvus_uri", uri)
    monkeypatch.setattr(settings, "milvus_token", None)
    monkeypatch.setattr(settings, "symbols_collection", names[0])
    monkeypatch.setattr(settings, "commits_collection", names[1])
    monkeypatch.setattr("server.store.milvus.registry._COLLECTION", names[2])
    # Flushes are rate limited, so closing would wait 10 seconds. test_milvus.py covers them.
    monkeypatch.setattr("server.store.milvus.database.Database.flush", AsyncMock())

    stores = build_stores(DIMENSIONS)
    try:
        yield stores
    finally:
        client = await stores.symbols._db.client()
        for name in names:
            if await client.has_collection(name):
                await client.delete(name, filter='id != ""')
        await stores.close()


@pytest.fixture(scope="session", autouse=True)
def _drop_milvus_collections() -> Iterator[None]:
    yield
    if uri := os.environ.get("TEST_MILVUS_URI"):
        from pymilvus import MilvusClient

        client = MilvusClient(uri=uri)
        for name in client.list_collections():
            if name.startswith(_MILVUS_PREFIX):
                client.drop_collection(name)
        client.close()


_Backend = Callable[[str, pytest.MonkeyPatch], AbstractAsyncContextManager[Stores]]
_BACKENDS: dict[str, tuple[str, _Backend]] = {
    "qdrant": ("TEST_QDRANT_URL", _qdrant),
    "pgvector": ("TEST_PGVECTOR_DSN", _pgvector),
    "milvus": ("TEST_MILVUS_URI", _milvus),
}


@pytest.fixture(params=_BACKENDS)
async def stores(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Stores]:
    variable, backend = _BACKENDS[request.param]
    url = os.environ.get(variable)
    if not url:
        pytest.skip(f"{variable} is not set")
    async with backend(url, monkeypatch) as built:
        await built.symbols.ensure_collection()
        await built.commits.ensure_collection()
        yield built
