from __future__ import annotations

from typing import Any

from pymilvus import AnnSearchRequest, RRFRanker

from server.config import settings
from server.store.base import SearchHit, SparseVector
from server.store.common import (
    FUZZY_MATCH_LIMIT,
    RRF_K,
    SYMBOL_TOKENS_FIELD,
    name_tokens,
    rank_by_name,
    symbol_point_id,
)
from server.store.milvus.convert import (
    from_payload,
    searchable,
    to_payload,
    to_sparse,
    to_varchar,
)
from server.store.milvus.database import Database, Where, dense_params

_EXACT_MATCH_LIMIT = 20

# Fields copied out of the payload for filtering and statistics.
_TEXT_FIELDS = (
    "service",
    "file_path",
    "file_hash",
    "symbol_name",
    "symbol_type",
    "chunk_tier",
    "language",
    "indexed_at",
)


class MilvusSymbolStore:
    def __init__(self, db: Database, dimensions: int) -> None:
        self._db = db
        self._collection = settings.symbols_collection
        self._dimensions = dimensions

    async def ensure_collection(self) -> None:
        await self._db.ensure_collection(
            self._collection,
            self._dimensions,
            # tokens: " place order ", so that LIKE "% ord%" finds the start of a word.
            texts=(*_TEXT_FIELDS, "tokens", "name_search"),
            sparse=True,
            inverted=(
                "service",
                "file_path",
                "symbol_name",
                "symbol_type",
                "chunk_tier",
            ),
            ngram=("tokens", "name_search"),
        )

    async def upsert_chunks(
        self,
        chunks: list[dict[str, Any]],
        dense_vectors: list[list[float]],
        sparse_vectors: list[SparseVector],
    ) -> list[str]:
        rows = []
        for chunk, dense, sparse in zip(chunks, dense_vectors, sparse_vectors):
            tokens = name_tokens(chunk.get(SYMBOL_TOKENS_FIELD) or "")
            rows.append(
                {
                    "id": symbol_point_id(
                        chunk["service"],
                        chunk["file_path"],
                        chunk["symbol_name"],
                        chunk["start_line"],
                    ),
                    **{f: to_varchar(chunk.get(f)) for f in _TEXT_FIELDS},
                    "tokens": to_varchar(f" {' '.join(tokens)} "),
                    "name_search": searchable(chunk["symbol_name"]),
                    "payload": to_payload(chunk),
                    "dense": dense,
                    "sparse": to_sparse(sparse),
                }
            )
        await self._db.upsert(self._collection, rows)
        return [r["id"] for r in rows]

    async def get_point_ids_by_file(self, service: str, file_path: str) -> set[str]:
        where = Where().equals(service=service, file_path=file_path)
        rows = await self._db.query(self._collection, where, ["id"])
        return {r["id"] for r in rows}

    async def delete_by_ids(self, point_ids: list[str]) -> None:
        if point_ids:
            client = await self._db.client()
            await client.delete(self._collection, ids=point_ids)

    async def delete_by_file(self, service: str, file_path: str) -> None:
        where = Where().equals(service=service, file_path=file_path)
        await self._db.delete(self._collection, where)

    async def delete_by_service(self, service: str) -> None:
        await self._db.delete(self._collection, Where().equals(service=service))

    async def get_indexed_file_hashes(self, service: str) -> dict[str, str]:
        rows = await self._db.scan(
            self._collection, ["file_path", "file_hash"], service=service
        )
        return {
            r["file_path"]: r["file_hash"]
            for r in rows
            if r["file_path"] and r["file_hash"]
        }

    async def get_file_info(self, file_path: str) -> dict[str, Any] | None:
        if not file_path:
            return None
        where = Where().equals(file_path=to_varchar(file_path))
        rows = await self._db.query(
            self._collection, where, ["service", "file_hash"], limit=1
        )
        if not rows:
            return None
        return {"service": rows[0]["service"], "file_hash": rows[0]["file_hash"]}

    async def search(
        self,
        dense_vector: list[float],
        sparse_vector: SparseVector,
        limit: int = 10,
        service: str | None = None,
        chunk_tier: str | None = None,
    ) -> list[SearchHit]:
        candidates = limit * 2
        where = Where().equals_if_set(service=service, chunk_tier=chunk_tier)
        requests = [
            AnnSearchRequest(
                data=[vector],
                anns_field=field,
                param=param,
                limit=candidates,
                expr=str(where),
                expr_params=where.params,
            )
            for field, vector, param in (
                ("dense", dense_vector, dense_params(candidates)),
                ("sparse", to_sparse(sparse_vector), {"metric_type": "IP"}),
            )
        ]
        client = await self._db.client()
        # Milvus counts ranks from 1 and RRF_K assumes 0, hence RRF_K - 1.
        (hits,) = await client.hybrid_search(
            self._collection,
            requests,
            RRFRanker(k=RRF_K - 1),
            limit=limit,
            output_fields=["payload"],
        )
        return [
            SearchHit(
                id=h["id"],
                payload=from_payload(h["entity"]["payload"]),
                score=h["distance"],
            )
            for h in hits
        ]

    async def find_by_name(
        self,
        name: str,
        symbol_type: str | None = None,
        service: str | None = None,
        chunk_tier: str | None = None,
        exact: bool = False,
    ) -> list[SearchHit]:
        async def find(*conditions: str, limit: int, **equals: str) -> list[SearchHit]:
            where = Where().equals(**equals)
            where.equals_if_set(
                symbol_type=symbol_type, service=service, chunk_tier=chunk_tier
            )
            for condition in conditions:
                where.raw(condition)
            rows = await self._db.query(
                self._collection, where, ["id", "payload"], limit=limit
            )
            return [
                SearchHit(id=r["id"], payload=from_payload(r["payload"])) for r in rows
            ]

        if not name:
            return []
        if exact:
            return await find(symbol_name=to_varchar(name), limit=_EXACT_MATCH_LIMIT)

        # Neither tokens (alphanumeric) nor searchable() text can break out of the quotes.
        wanted = searchable(name)
        hits: list[SearchHit] = []
        if tokens := name_tokens(name):
            words = [f'tokens like "% {t}%"' for t in tokens]
            hits = await find(*words, limit=FUZZY_MATCH_LIMIT)
        if not hits:
            # A fragment from the middle of a word ("rder").
            hits = await find(f'name_search like "%{wanted}%"', limit=FUZZY_MATCH_LIMIT)
        if len(hits) == FUZZY_MATCH_LIMIT:
            # The limit may have cut off the best matches, so ask for them directly.
            best = await find(f'name_search == "{wanted}"', limit=FUZZY_MATCH_LIMIT)
            best += await find(f'name_search like "{wanted}%"', limit=FUZZY_MATCH_LIMIT)
            hits = list({h.id: h for h in best + hits}.values())
        return rank_by_name(hits, name)[:FUZZY_MATCH_LIMIT]

    async def get_service_stats(self) -> list[dict[str, Any]]:
        rows = await self._db.scan(
            self._collection, ["service", "file_path", "language", "indexed_at"]
        )
        services: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            services.setdefault(row["service"], []).append(row)
        return [
            {
                "service": service,
                "chunk_count": len(group),
                "file_count": len({r["file_path"] for r in group}),
                "languages": sorted({r["language"] for r in group}),
                "last_indexed": max(r["indexed_at"] for r in group) or None,
            }
            for service, group in services.items()
        ]

    async def get_indexed_services(self) -> list[str]:
        rows = await self._db.scan(self._collection, ["service"])
        return sorted({r["service"] for r in rows if r["service"]})

    async def collection_info(self) -> dict[str, Any]:
        rows = await self._db.query(self._collection, Where(), ["count(*)"])
        return {
            "collection": self._collection,
            "total_vectors": rows[0]["count(*)"],
            "status": "ready",
            "vector_size": self._dimensions,
        }
