from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from pymilvus import AsyncMilvusClient, CollectionSchema, DataType
from pymilvus.client.types import LoadState

from server.config import settings
from server.store.common import WRITE_CONCURRENCY, is_cleartext_remote
from server.store.milvus.convert import MAX_VARCHAR, batches

logger = logging.getLogger(__name__)

# NGRAM indexes and partial updates both work from here on.
_MIN_VERSION = (2, 6, 2)

_MAX_PAYLOAD_PIECES = 4096

# Same index settings as the Qdrant backend. `ef` is how many candidates a search keeps,
# and must be at least the number of results asked for.
_HNSW = {
    "index_type": "HNSW",
    "metric_type": "COSINE",
    "params": {"M": 16, "efConstruction": 128},
}
_MIN_EF = 128

# Seconds without writes after which new data is flushed. Until then Milvus searches it
# through a coarse temporary index (up to 24 hours for small amounts), and searches within
# one service missed 40% or more of the best matches in a test. Flushing builds the real
# index. Milvus allows one flush per collection every 10 seconds by default.
FLUSH_AFTER = 10.0
_FLUSH_TIMEOUT = 30.0


def dense_params(limit: int) -> dict[str, Any]:
    return {"metric_type": "COSINE", "params": {"ef": max(limit, _MIN_EF)}}


def _check_version(version: str) -> None:
    match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", version)
    if match is None:
        return  # a managed service with its own naming; let it try
    # Without a patch number ("2.6"), assume a recent one.
    parsed = tuple(int(n) if n is not None else 999 for n in match.groups())
    if parsed < _MIN_VERSION:
        raise RuntimeError(
            f"Milvus {version} is too old: semcode needs 2.6.2 or later."
        )


class Where:
    """Builds a filter expression whose values are always bound as parameters."""

    def __init__(self) -> None:
        self.params: dict[str, Any] = {}
        self._conditions: list[str] = []

    def equals(self, **fields: str) -> Where:
        for field, value in fields.items():
            self._conditions.append(f"{field} == {{{field}}}")
            self.params[field] = value
        return self

    def equals_if_set(self, **fields: str | None) -> Where:
        """Like `equals`, but an empty value means "don't filter on this field"."""
        return self.equals(**{f: v for f, v in fields.items() if v})

    def raw(self, condition: str) -> Where:
        """Add a condition that contains no outside text, or only sanitized text."""
        self._conditions.append(condition)
        return self

    def __str__(self) -> str:
        return " and ".join(self._conditions)


class Database:
    """The Milvus client all stores share, connected on first use."""

    def __init__(self) -> None:
        self._uri = settings.milvus_uri
        if "://" not in self._uri:
            raise RuntimeError(
                f"MILVUS_URI must be a server address such as http://localhost:19530, "
                f"not {self._uri!r}. Milvus Lite files are not supported."
            )
        self._token = (
            settings.milvus_token.get_secret_value() if settings.milvus_token else ""
        )
        self._client: AsyncMilvusClient | None = None
        self._lock = asyncio.Lock()
        self._unflushed: set[str] = set()
        self._flush_task: asyncio.Task[None] | None = None
        if self._token and is_cleartext_remote(self._uri):
            logger.warning(
                "MILVUS_TOKEN is set but MILVUS_URI is plain http to a non-local host, "
                "so the token is sent in cleartext. Use https://."
            )

    async def client(self) -> AsyncMilvusClient:
        async with self._lock:
            if self._client is None:
                client = AsyncMilvusClient(
                    uri=self._uri, token=self._token, db_name=settings.milvus_db_name
                )
                try:
                    _check_version(await client.get_server_version())
                except BaseException:
                    await client.close()
                    raise
                self._client = client
            return self._client

    async def ensure_collection(
        self,
        name: str,
        dimensions: int,
        *,
        texts: tuple[str, ...] = (),
        flags: tuple[str, ...] = (),
        sparse: bool = False,
        inverted: tuple[str, ...] = (),
        ngram: tuple[str, ...] = (),
    ) -> None:
        """Create a collection if missing; raise if its vector size doesn't match.

        Every collection has an `id`, a `payload` and a `dense` vector, plus the given
        text and boolean fields.
        """
        client = await self.client()
        if await client.has_collection(name):
            await self._validate_dimensions(name, dimensions)
            # Loading takes about half a second even when there is nothing to do.
            state = await client.get_load_state(name)
            if state["state"] != LoadState.Loaded:
                await client.load_collection(name)
            # A previous process may have been killed before it could flush.
            self._schedule_flush(name)
            return

        schema: CollectionSchema = AsyncMilvusClient.create_schema(
            auto_id=False, enable_dynamic_field=False
        )
        schema.add_field("id", DataType.VARCHAR, is_primary=True, max_length=36)
        for field in texts:
            schema.add_field(field, DataType.VARCHAR, max_length=MAX_VARCHAR)
        for field in flags:
            schema.add_field(field, DataType.BOOL)
        schema.add_field(
            "payload",
            DataType.ARRAY,
            element_type=DataType.VARCHAR,
            max_length=MAX_VARCHAR,
            max_capacity=_MAX_PAYLOAD_PIECES,
        )
        schema.add_field("dense", DataType.FLOAT_VECTOR, dim=dimensions)

        indexes = client.prepare_index_params()
        indexes.add_index("dense", **_HNSW)
        if sparse:
            schema.add_field("sparse", DataType.SPARSE_FLOAT_VECTOR)
            indexes.add_index(
                "sparse", index_type="SPARSE_INVERTED_INDEX", metric_type="IP"
            )
        for field in inverted:
            indexes.add_index(field, index_type="INVERTED")
        for field in ngram:
            indexes.add_index(
                field, index_type="NGRAM", params={"min_gram": 2, "max_gram": 3}
            )
        # Strong: a read sees every write that finished before it. Indexing reads its own
        # writes, and the default can be seconds behind.
        await client.create_collection(
            name, schema=schema, index_params=indexes, consistency_level="Strong"
        )

    async def _validate_dimensions(self, name: str, dimensions: int) -> None:
        client = await self.client()
        fields = (await client.describe_collection(name))["fields"]
        actual = next(int(f["params"]["dim"]) for f in fields if f["name"] == "dense")
        if actual != dimensions:
            raise RuntimeError(
                f"Milvus collection {name!r} was created with vector size {actual}, but "
                "the configured embedding provider produces vectors of size "
                f"{dimensions}. Either revert EMBEDDINGS_PROVIDER to the original "
                "setting, or drop the collection (this deletes the existing index) and "
                "reindex."
            )

    async def upsert(
        self, name: str, rows: list[dict[str, Any]], **kwargs: Any
    ) -> None:
        client = await self.client()
        for batch in batches(rows):
            await client.upsert(name, batch, **kwargs)
            self._schedule_flush(name)

    def _schedule_flush(self, name: str) -> None:
        """Flush `name` once writes have paused, restarting the wait on each write."""
        self._unflushed.add(name)
        if self._flush_task is not None:
            self._flush_task.cancel()
        self._flush_task = asyncio.create_task(self._flush_later())

    async def _flush_later(self) -> None:
        await asyncio.sleep(FLUSH_AFTER)
        # A write from here on starts a new wait instead of cancelling this flush.
        self._flush_task = None
        await self.flush()

    async def flush(self) -> None:
        """Make Milvus index everything written so far. Failing only costs accuracy."""
        client = await self.client()
        while self._unflushed:
            name = self._unflushed.pop()
            try:
                await client.flush(name, timeout=_FLUSH_TIMEOUT)
            except Exception as exc:  # noqa: BLE001 — the data itself is already stored
                logger.warning("Could not flush Milvus collection %s: %s", name, exc)

    async def query(
        self, name: str, where: Where, fields: list[str], limit: int | None = None
    ) -> list[dict[str, Any]]:
        client = await self.client()
        return await client.query(
            name,
            filter=str(where),
            filter_params=where.params,
            output_fields=fields,
            **({} if limit is None else {"limit": limit}),
        )

    async def scan(
        self, name: str, fields: list[str], service: str | None = None
    ) -> list[dict[str, Any]]:
        """Read all rows, or all rows of one service.

        Split by the first digit of the id, because one response can't exceed 100 MB.
        """
        semaphore = asyncio.Semaphore(WRITE_CONCURRENCY)

        async def read(digit: str) -> list[dict[str, Any]]:
            where = Where().raw(f'id like "{digit}%"').equals_if_set(service=service)
            async with semaphore:
                return await self.query(name, where, fields)

        parts = await asyncio.gather(*(read(d) for d in "0123456789abcdef"))
        return [row for part in parts for row in part]

    async def delete(self, name: str, where: Where) -> None:
        client = await self.client()
        await client.delete(name, filter=str(where), filter_params=where.params)

    async def close(self) -> None:
        if self._flush_task is not None:
            self._flush_task.cancel()
        if self._client is not None:
            await self.flush()
            await self._client.close()
