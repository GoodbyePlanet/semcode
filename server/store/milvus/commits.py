from __future__ import annotations

import re
from typing import Any

from server.config import settings
from server.store.base import SearchHit
from server.store.common import commit_point_id
from server.store.milvus.convert import from_payload, to_payload, to_varchar
from server.store.milvus.database import Database, Where, dense_params

# Commits read back at once when adding diffs; payloads can exceed 100 KB each.
_UPDATE_BATCH = 100


class MilvusCommitStore:
    def __init__(self, db: Database, dimensions: int) -> None:
        self._db = db
        self._collection = settings.commits_collection
        self._dimensions = dimensions

    async def ensure_collection(self) -> None:
        await self._db.ensure_collection(
            self._collection,
            self._dimensions,
            texts=("service", "sha"),
            flags=("has_diff",),
            inverted=("service", "sha"),
        )

    async def get_indexed_shas(self, service: str) -> set[str]:
        rows = await self._db.scan(self._collection, ["sha"], service=service)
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
        await self._db.upsert(
            self._collection,
            [
                {
                    "id": commit_point_id(service, p["sha"]),
                    "service": service,
                    "sha": p["sha"],
                    "has_diff": p.get("has_diff") is True,
                    "payload": to_payload(p),
                    "dense": vector,
                }
                for p, vector in zip(payloads, vectors, strict=True)
            ],
        )

    async def search(
        self,
        query_vector: list[float],
        service: str | None = None,
        limit: int = 10,
    ) -> list[SearchHit]:
        where = Where().equals_if_set(service=service)
        client = await self._db.client()
        (hits,) = await client.search(
            self._collection,
            data=[query_vector],
            anns_field="dense",
            filter=str(where),
            filter_params=where.params,
            limit=limit,
            search_params=dense_params(limit),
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

    async def get_commit_by_sha(
        self, sha: str, service: str | None = None
    ) -> dict[str, Any] | None:
        if not sha:
            return None
        candidates = [Where().equals(sha=to_varchar(sha))]
        # Only plain characters may go into a pattern; nothing else starts a SHA anyway.
        if re.fullmatch(r"[0-9A-Za-z]+", sha):
            candidates.append(Where().raw(f'sha like "{sha}%"'))
        for where in candidates:
            where.equals_if_set(service=service)
            if rows := await self._db.query(
                self._collection, where, ["payload"], limit=1
            ):
                return from_payload(rows[0]["payload"])
        return None

    async def get_commits_without_diffs(self, service: str) -> list[str]:
        rows = await self._db.scan(
            self._collection, ["sha", "has_diff"], service=service
        )
        return [r["sha"] for r in rows if not r["has_diff"]]

    async def update_commit_diffs(
        self, service: str, payloads: list[dict[str, Any]]
    ) -> None:
        diffs = {commit_point_id(service, p["sha"]): p for p in payloads}
        ids = list(diffs)
        client = await self._db.client()
        for i in range(0, len(ids), _UPDATE_BATCH):
            # Commits that aren't stored are missing from the result, so none is created.
            stored = await client.get(
                self._collection,
                ids=ids[i : i + _UPDATE_BATCH],
                output_fields=["payload"],
            )
            rows = []
            for row in stored:
                diff = diffs[row["id"]]
                merged = from_payload(row["payload"]) | {
                    "files": diff.get("files", []),
                    "has_diff": diff.get("has_diff", False),
                    "diff_truncated": diff.get("diff_truncated", False),
                }
                rows.append(
                    {
                        "id": row["id"],
                        "has_diff": merged["has_diff"] is True,
                        "payload": to_payload(merged),
                    }
                )
            await self._db.upsert(self._collection, rows, partial_update=True)

    async def get_indexed_services(self) -> list[str]:
        rows = await self._db.scan(self._collection, ["service"])
        return sorted({r["service"] for r in rows if r["service"]})

    async def delete_by_service(self, service: str) -> None:
        await self._db.delete(self._collection, Where().equals(service=service))
