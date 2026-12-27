from __future__ import annotations

import logging
import sys
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import SecretStr, ValidationError
from qdrant_client import AsyncQdrantClient
from qdrant_client.models import (
    Distance,
    PointStruct,
    SparseVectorParams,
    VectorParams,
)
from qdrant_client.models import SparseVector as QdrantSparseVector

from server.config import Settings, settings
from server.store.base import SparseVector
from server.store.common import RRF_K
from server.store.factory import build_stores
from server.store.qdrant import (
    QdrantCommitStore,
    QdrantServiceRegistry,
    QdrantStore,
)


def test_default_backend_is_qdrant(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VECTOR_STORE", raising=False)

    assert Settings(_env_file=None).vector_store == "qdrant"


def test_unknown_backend_fails_validation() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, VECTOR_STORE="nope")


@pytest.mark.parametrize(
    ("backend", "driver"), [("pgvector", "asyncpg"), ("milvus", "pymilvus")]
)
def test_missing_driver_names_the_extra(
    monkeypatch: pytest.MonkeyPatch, backend: str, driver: str
) -> None:
    monkeypatch.setattr(settings, "vector_store", backend)
    for module in [m for m in sys.modules if m.startswith(f"server.store.{backend}")]:
        monkeypatch.delitem(sys.modules, module)
    monkeypatch.setitem(sys.modules, driver, None)

    with pytest.raises(RuntimeError, match=f"--extra {backend}"):
        build_stores(dimensions=8)


async def test_qdrant_stores_share_one_client_closed_once() -> None:
    client = AsyncMock()
    with patch(
        "server.store.qdrant.make_qdrant_client", return_value=client
    ) as factory:
        stores = build_stores(dimensions=8)

    factory.assert_called_once_with()
    assert isinstance(stores.symbols, QdrantStore)
    assert isinstance(stores.commits, QdrantCommitStore)
    assert isinstance(stores.registry, QdrantServiceRegistry)
    assert stores.symbols._client is client
    assert stores.commits._client is client
    assert stores.registry._client is client

    await stores.close()

    client.close.assert_awaited_once_with()


@pytest.mark.parametrize(
    ("url", "warns"),
    [("http://qdrant.example.com:6333", True), ("http://localhost:6333", False)],
)
def test_warns_when_api_key_goes_over_cleartext(
    monkeypatch: pytest.MonkeyPatch, caplog, url: str, warns: bool
) -> None:
    monkeypatch.setattr(settings, "qdrant_url", url)
    monkeypatch.setattr(settings, "qdrant_api_key", SecretStr("k"))

    with (
        patch("server.store.qdrant.make_qdrant_client"),
        caplog.at_level(logging.WARNING, logger="server.store.qdrant"),
    ):
        build_stores(dimensions=8)

    assert ("cleartext" in caplog.text) is warns


@pytest.mark.parametrize(
    "names",
    [
        ("SYMBOLS_COLLECTION", "COMMITS_COLLECTION"),
        ("QDRANT_COLLECTION", "QDRANT_COMMITS_COLLECTION"),
    ],
)
def test_collection_names_accept_new_and_old_variables(
    monkeypatch: pytest.MonkeyPatch, names: tuple[str, str]
) -> None:
    monkeypatch.setenv(names[0], "my-symbols")
    monkeypatch.setenv(names[1], "my-commits")

    cfg = Settings(_env_file=None)

    assert cfg.symbols_collection == "my-symbols"
    assert cfg.commits_collection == "my-commits"


async def test_qdrant_fusion_scores_match_rrf_k() -> None:
    """RRF_K must describe what Qdrant does, since other backends copy it."""
    client = AsyncQdrantClient(":memory:")
    store = QdrantStore(client, dimensions=2)
    await client.create_collection(
        store._collection,
        vectors_config={"text-dense": VectorParams(size=2, distance=Distance.COSINE)},
        sparse_vectors_config={"text-sparse": SparseVectorParams()},
    )
    await client.upsert(
        store._collection,
        points=[
            PointStruct(
                id=i,
                vector={
                    "text-dense": dense,
                    "text-sparse": QdrantSparseVector(indices=[token], values=[1.0]),
                },
                payload={"symbol_name": name},
            )
            for i, name, dense, token in [
                (1, "both", [1.0, 0.0], 5),
                (2, "dense_only", [0.5, 0.5], 9),
            ]
        ],
    )

    hits = await store.search([1.0, 0.0], SparseVector(indices=[5], values=[1.0]))

    assert [h.payload["symbol_name"] for h in hits] == ["both", "dense_only"]
    assert [h.score for h in hits] == pytest.approx([2 / RRF_K, 1 / (RRF_K + 1)])
    assert {type(h.id) for h in hits} == {str}
    await client.close()
