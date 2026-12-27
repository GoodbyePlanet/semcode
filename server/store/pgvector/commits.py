from __future__ import annotations

import json
from typing import Any

from server.config import settings
from server.store.base import SearchHit
from server.store.common import commit_point_id
from server.store.pgvector.convert import clean_text, like_literal, to_json
from server.store.pgvector.database import Database, quote_table, vector_type


class PgCommitStore:
    def __init__(self, db: Database, dimensions: int) -> None:
        self._db = db
        self._name = settings.commits_collection
        self._table = quote_table(self._name)
        self._dimensions = dimensions
        self._vector = vector_type(dimensions)

    async def ensure_collection(self) -> None:
        await self._db.ensure_table(
            self._name,
            f"""
            id uuid PRIMARY KEY,
            service text NOT NULL,
            sha text NOT NULL,
            has_diff boolean NOT NULL,
            embedding {self._vector}({self._dimensions}) NOT NULL,
            payload jsonb NOT NULL
            """,
            {
                "embedding": f"hnsw (embedding {self._vector}_cosine_ops) "
                "WITH (m = 16, ef_construction = 128)",
                "service": "btree (service)",
                # text_pattern_ops lets LIKE 'abc%' use the index in any locale.
                "sha": "btree (sha text_pattern_ops)",
            },
        )
        await self._db.validate_dimensions(self._name, self._dimensions)

    async def get_indexed_shas(self, service: str) -> set[str]:
        rows = await self._db.fetch(
            f"SELECT sha FROM {self._table} WHERE service = $1", service
        )
        return {r["sha"] for r in rows}

    async def upsert_commits(
        self,
        service: str,
        payloads: list[dict[str, Any]],
        vectors: list[list[float]],
    ) -> None:
        if len(payloads) != len(vectors):
            raise ValueError(
                f"Embedding count mismatch: {len(vectors)} vectors "
                f"for {len(payloads)} commits"
            )
        await self._db.executemany(
            f"""
            INSERT INTO {self._table} (id, service, sha, has_diff, embedding, payload)
            VALUES ($1, $2, $3, $4, $5, $6::jsonb)
            ON CONFLICT (id) DO UPDATE
            SET has_diff = excluded.has_diff, embedding = excluded.embedding,
                payload = excluded.payload
            """,
            [
                (
                    commit_point_id(service, p["sha"]),
                    service,
                    p["sha"],
                    p.get("has_diff") is True,
                    vector,
                    to_json(p),
                )
                for p, vector in zip(payloads, vectors, strict=True)
            ],
        )

    async def search(
        self,
        query_vector: list[float],
        service: str | None = None,
        limit: int = 10,
    ) -> list[SearchHit]:
        args: list[Any] = [query_vector, limit]
        condition = "true"
        if service:
            args.append(clean_text(service))
            condition = "service = $3"
        # The index may return rows slightly out of order, so sort them again.
        query = f"""
            WITH nearest AS MATERIALIZED (
                SELECT id, payload, embedding <=> $1 AS distance FROM {self._table}
                WHERE {condition} ORDER BY embedding <=> $1 LIMIT $2
            )
            SELECT id, payload, 1 - distance AS score FROM nearest ORDER BY distance, id
        """
        async with self._db.vector_search(limit) as conn:
            rows = await conn.fetch(query, *args)
        return [
            SearchHit(
                id=str(r["id"]), payload=json.loads(r["payload"]), score=r["score"]
            )
            for r in rows
        ]

    async def get_commit_by_sha(
        self, sha: str, service: str | None = None
    ) -> dict[str, Any] | None:
        args = [f"{like_literal(sha)}%"]
        condition = "sha LIKE $1"
        if service:
            args.append(clean_text(service))
            condition += " AND service = $2"
        # An exact match is the shortest string with this prefix, so it sorts first.
        rows = await self._db.fetch(
            f"SELECT payload FROM {self._table} WHERE {condition} "
            'ORDER BY sha COLLATE "C", id LIMIT 1',
            *args,
        )
        return json.loads(rows[0]["payload"]) if rows else None

    async def get_commits_without_diffs(self, service: str) -> list[str]:
        rows = await self._db.fetch(
            f"SELECT sha FROM {self._table} WHERE service = $1 AND NOT has_diff",
            service,
        )
        return [r["sha"] for r in rows]

    async def update_commit_diffs(
        self, service: str, payloads: list[dict[str, Any]]
    ) -> None:
        await self._db.executemany(
            f"""
            UPDATE {self._table} SET has_diff = $2, payload = payload || $3::jsonb
            WHERE id = $1
            """,
            [
                (
                    commit_point_id(service, p["sha"]),
                    p.get("has_diff") is True,
                    to_json(
                        {
                            "files": p.get("files", []),
                            "has_diff": p.get("has_diff", False),
                            "diff_truncated": p.get("diff_truncated", False),
                        }
                    ),
                )
                for p in payloads
            ],
        )

    async def get_indexed_services(self) -> list[str]:
        rows = await self._db.fetch(
            f"SELECT DISTINCT service FROM {self._table} WHERE service <> ''"
        )
        return sorted(r["service"] for r in rows)

    async def delete_by_service(self, service: str) -> None:
        await self._db.execute(f"DELETE FROM {self._table} WHERE service = $1", service)
