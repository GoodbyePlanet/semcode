"""Milvus answers from a temporary index until data is flushed, and from the real indexes
afterwards. The contract tests only see the former, so this covers the latter."""

from __future__ import annotations

import asyncio
import math
import os
import random
import uuid
from collections.abc import AsyncIterator
from dataclasses import replace

import pytest

from server.config import settings
from server.store.base import SearchHit, SparseVector, Stores
from server.store.factory import build_stores
from tests.store_contract.helpers import names, sparse, symbol

pytestmark = pytest.mark.integration

_DIMENSIONS = 128
_COUNT = 5_000
_RARE_EVERY = 100


@pytest.fixture
async def milvus(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Stores]:
    uri = os.environ.get("TEST_MILVUS_URI")
    if not uri:
        pytest.skip("TEST_MILVUS_URI is not set")
    collection = f"contract_{uuid.uuid4().hex}"
    monkeypatch.setattr(settings, "vector_store", "milvus")
    monkeypatch.setattr(settings, "milvus_uri", uri)
    monkeypatch.setattr(settings, "milvus_token", None)
    monkeypatch.setattr(settings, "symbols_collection", collection)
    monkeypatch.setattr("server.store.milvus.database.FLUSH_AFTER", 0.5)
    stores = build_stores(_DIMENSIONS)
    try:
        yield stores
    finally:
        client = await stores.symbols._db.client()
        await client.drop_collection(collection)
        stores.symbols._db._unflushed.clear()
        await stores.close()


async def test_searches_are_accurate_once_writes_pause(milvus: Stores) -> None:
    store = milvus.symbols
    await store.ensure_collection()
    rng = random.Random(1)

    def vector() -> list[float]:
        return [rng.gauss(0, 1) for _ in range(_DIMENSIONS)]

    vectors = [vector() for _ in range(_COUNT)]
    chunks = [
        symbol(
            f"placeOrder{i}",
            start_line=i,
            service="rare" if i % _RARE_EVERY == 0 else "big",
        )
        for i in range(_COUNT)
    ]
    tokens = [sparse({i + 1: 1.0}) for i in range(_COUNT)]
    await store.upsert_chunks(chunks, vectors, tokens)

    query = vector()
    by_similarity = sorted(
        range(0, _COUNT, _RARE_EVERY),
        key=lambda i: -math.sumprod(query, vectors[i]) / math.hypot(*vectors[i]),
    )
    expected = [f"placeOrder{i}" for i in by_similarity[:10]]
    hits: list[SearchHit] = []
    for _ in range(60):  # indexing takes several seconds after the flush
        # No keywords, so only the dense ranking counts.
        hits = await store.search(query, SparseVector([], []), service="rare")
        if names(hits) == expected:
            break
        await asyncio.sleep(1)
    assert names(hits) == expected

    (hit,) = await store.find_by_name("placeOrder4321", exact=True)
    assert names(await store.find_by_name("Order4321")) == names([hit])
    assert names(await store.find_by_name("rder4321")) == names([hit])
    assert (await store.search(vectors[4321], tokens[4321]))[0] == replace(
        hit, score=1.0
    )
