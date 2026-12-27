from __future__ import annotations

import json
from typing import Any

from asyncpg import Record

from server.config import settings
from server.store.base import SearchHit, SparseVector
from server.store.common import (
    FUZZY_MATCH_LIMIT,
    RRF_K,
    SYMBOL_TOKENS_FIELD,
    rank_by_name,
    symbol_point_id,
)
from server.store.pgvector.convert import (
    SPARSE_DIMENSIONS,
    clean_text,
    like_literal,
    name_tokens,
    prefix_tsquery,
    to_json,
    to_sparsevec,
)
from server.store.pgvector.database import Database, quote_table, vector_type

_EXACT_MATCH_LIMIT = 20

# Columns copied out of the payload for filtering and statistics.
_TEXT_COLUMNS = (
    "service",
    "file_path",
    "file_hash",
    "symbol_name",
    "symbol_type",
    "chunk_tier",
    "language",
    "indexed_at",
)


def _to_hit(row: Record) -> SearchHit:
    return SearchHit(
        id=str(row["id"]),
        payload=json.loads(row["payload"]),
        score=row.get("score") or 0.0,
    )


class _Where:
    """Builds a WHERE clause whose values are always bound as parameters."""

    def __init__(self, *args: Any) -> None:
        self.args = list(args)
        self._conditions = ["true"]

    def add(self, condition: str, value: Any) -> None:
        self.args.append(value)
        self._conditions.append(condition.format(f"${len(self.args)}"))

    def add_equals(self, **columns: str | None) -> None:
        for column, value in columns.items():
            if value:
                self.add(f"{column} = {{}}", clean_text(value))

    def __str__(self) -> str:
        return " AND ".join(self._conditions)


class PgSymbolStore:
    def __init__(self, db: Database, dimensions: int) -> None:
        self._db = db
        self._name = settings.symbols_collection
        self._table = quote_table(self._name)
        self._dimensions = dimensions
        self._vector = vector_type(dimensions)

    async def ensure_collection(self) -> None:
        text_columns = ", ".join(f"{c} text" for c in _TEXT_COLUMNS)
        await self._db.ensure_table(
            self._name,
            f"""
            id uuid PRIMARY KEY, {text_columns},
            name_tokens tsvector NOT NULL,
            embedding {self._vector}({self._dimensions}) NOT NULL,
            sparse sparsevec({SPARSE_DIMENSIONS}) NOT NULL,
            payload jsonb NOT NULL
            """,
            {
                "embedding": f"hnsw (embedding {self._vector}_cosine_ops) "
                "WITH (m = 16, ef_construction = 128)",
                "service": "btree (service)",
                # Hash, because btree rejects values above about 2,700 bytes.
                "file": "hash (file_path)",
                "name": "hash (symbol_name)",
                "tokens": "gin (name_tokens)",
                "trgm": "gin (symbol_name gin_trgm_ops)",
            },
        )
        await self._db.validate_dimensions(self._name, self._dimensions)

    async def upsert_chunks(
        self,
        chunks: list[dict[str, Any]],
        dense_vectors: list[list[float]],
        sparse_vectors: list[SparseVector],
    ) -> list[str]:
        ids = []
        rows = []
        for chunk, dense, sparse in zip(chunks, dense_vectors, sparse_vectors):
            point_id = symbol_point_id(
                chunk["service"],
                chunk["file_path"],
                chunk["symbol_name"],
                chunk["start_line"],
            )
            ids.append(point_id)
            texts = (chunk.get(c) for c in _TEXT_COLUMNS)
            rows.append(
                (
                    point_id,
                    *(None if t is None else clean_text(t) for t in texts),
                    name_tokens(chunk.get(SYMBOL_TOKENS_FIELD) or ""),
                    dense,
                    to_sparsevec(sparse),
                    to_json(chunk),
                )
            )
        columns = [*_TEXT_COLUMNS, "name_tokens", "embedding", "sparse", "payload"]
        n = len(_TEXT_COLUMNS) + 2  # $1 is the id, then the text columns
        values = [f"${i}" for i in range(1, n)]
        values += [f"array_to_tsvector(${n}::text[])", f"${n + 1}", f"${n + 2}"]
        values += [f"${n + 3}::jsonb"]
        # One statement per row, because a batch can contain the same id twice and a
        # multi-row INSERT would reject that.
        await self._db.executemany(
            f"""
            INSERT INTO {self._table} (id, {", ".join(columns)})
            VALUES ({", ".join(values)})
            ON CONFLICT (id) DO UPDATE
            SET {", ".join(f"{c} = excluded.{c}" for c in columns)}
            """,
            rows,
        )
        return ids

    async def get_point_ids_by_file(self, service: str, file_path: str) -> set[str]:
        rows = await self._db.fetch(
            f"SELECT id FROM {self._table} WHERE service = $1 AND file_path = $2",
            service,
            file_path,
        )
        return {str(r["id"]) for r in rows}

    async def delete_by_ids(self, point_ids: list[str]) -> None:
        if point_ids:
            await self._db.execute(
                f"DELETE FROM {self._table} WHERE id = ANY($1::uuid[])", point_ids
            )

    async def delete_by_file(self, service: str, file_path: str) -> None:
        await self._db.execute(
            f"DELETE FROM {self._table} WHERE service = $1 AND file_path = $2",
            service,
            file_path,
        )

    async def delete_by_service(self, service: str) -> None:
        await self._db.execute(f"DELETE FROM {self._table} WHERE service = $1", service)

    async def get_indexed_file_hashes(self, service: str) -> dict[str, str]:
        rows = await self._db.fetch(
            f"""
            SELECT DISTINCT ON (file_path) file_path, file_hash FROM {self._table}
            WHERE service = $1 AND file_path <> '' AND file_hash <> ''
            """,
            service,
        )
        return {r["file_path"]: r["file_hash"] for r in rows}

    async def get_file_info(self, file_path: str) -> dict[str, Any] | None:
        rows = await self._db.fetch(
            f"SELECT service, file_hash FROM {self._table} WHERE file_path = $1 LIMIT 1",
            clean_text(file_path),
        )
        return dict(rows[0]) if rows else None

    async def search(
        self,
        dense_vector: list[float],
        sparse_vector: SparseVector,
        limit: int = 10,
        service: str | None = None,
        chunk_tier: str | None = None,
    ) -> list[SearchHit]:
        candidates = limit * 2
        where = _Where(dense_vector, to_sparsevec(sparse_vector), candidates, limit)
        where.add_equals(service=service, chunk_tier=chunk_tier)
        # - `sparse <#> $2` is the negative dot product, 0 when no token matches. The
        #   keyword list is computed exactly: HNSW can't index symbols with more than
        #   1,000 tokens.
        # - row_number() counts from 1 and RRF_K assumes 0, hence RRF_K - 1.
        query = f"""
            WITH dense AS MATERIALIZED (
                SELECT id, embedding <=> $1 AS distance FROM {self._table}
                WHERE {where} ORDER BY embedding <=> $1 LIMIT $3
            ), keyword AS MATERIALIZED (
                SELECT id, distance FROM (
                    SELECT id, sparse <#> $2 AS distance FROM {self._table}
                    WHERE {where} OFFSET 0
                ) scored
                WHERE distance < 0 ORDER BY distance, id LIMIT $3
            ), ranked AS (
                SELECT id, row_number() OVER (ORDER BY distance, id) AS rank FROM dense
                UNION ALL
                SELECT id, row_number() OVER (ORDER BY distance, id) FROM keyword
            ), fused AS (
                SELECT id, sum(1.0::float8 / ({RRF_K - 1} + rank)) AS score
                FROM ranked GROUP BY id ORDER BY score DESC, id LIMIT $4
            )
            SELECT id, payload, score FROM fused JOIN {self._table} USING (id)
            ORDER BY score DESC, id
        """
        async with self._db.vector_search(candidates) as conn:
            rows = await conn.fetch(query, *where.args)
        return [_to_hit(r) for r in rows]

    async def find_by_name(
        self,
        name: str,
        symbol_type: str | None = None,
        service: str | None = None,
        chunk_tier: str | None = None,
        exact: bool = False,
    ) -> list[SearchHit]:
        async def find(condition: str, value: str, limit: int) -> list[SearchHit]:
            where = _Where()
            where.add(condition, value)
            where.add_equals(
                symbol_type=symbol_type, service=service, chunk_tier=chunk_tier
            )
            # Best matches first, so the limit can't cut them off. Ordering by id alone
            # would also tempt the planner to walk the primary key, not the name index.
            where.args.append(clean_text(name).lower())
            wanted = f"${len(where.args)}::text"
            rows = await self._db.fetch(
                f"""
                SELECT id, payload FROM {self._table} WHERE {where}
                ORDER BY lower(symbol_name) = {wanted} DESC,
                         starts_with(lower(symbol_name), {wanted}) DESC, id
                LIMIT {limit}
                """,
                *where.args,
            )
            return [_to_hit(r) for r in rows]

        if exact:
            return await find("symbol_name = {}", clean_text(name), _EXACT_MATCH_LIMIT)

        hits: list[SearchHit] = []
        if tokens := prefix_tsquery(name):
            hits = await find(
                "name_tokens @@ {}::text::tsquery", tokens, FUZZY_MATCH_LIMIT
            )
        if not hits:
            # A fragment from the middle of a token ("rder"), served by the trigram
            # index when it has at least 3 characters.
            hits = await find(
                "symbol_name ILIKE {}", f"%{like_literal(name)}%", FUZZY_MATCH_LIMIT
            )
        return rank_by_name(hits, name)

    async def get_service_stats(self) -> list[dict[str, Any]]:
        rows = await self._db.fetch(
            f"""
            SELECT service, count(*) AS chunk_count,
                   count(DISTINCT file_path) AS file_count,
                   array_agg(DISTINCT coalesce(language, '')) AS languages,
                   max(indexed_at COLLATE "C") AS last_indexed
            FROM {self._table} GROUP BY service
            """
        )
        return [dict(r) for r in rows]

    async def get_indexed_services(self) -> list[str]:
        rows = await self._db.fetch(
            f"SELECT DISTINCT service FROM {self._table} WHERE service <> ''"
        )
        return sorted(r["service"] for r in rows)

    async def collection_info(self) -> dict[str, Any]:
        rows = await self._db.fetch(f"SELECT count(*) AS n FROM {self._table}")
        return {
            "collection": self._name,
            "total_vectors": rows[0]["n"],
            "status": "ready",
            "vector_size": self._dimensions,
        }
