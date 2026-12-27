from __future__ import annotations

import json

from server.config import ServiceConfig
from server.store.common import payload_to_service, service_to_payload
from server.store.pgvector.convert import to_json
from server.store.pgvector.database import Database, quote_table

_NAME = "service_registry"
_TABLE = quote_table(_NAME)


class PgServiceRegistry:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def _ensure_table(self) -> None:
        await self._db.ensure_table(
            _NAME, "name text PRIMARY KEY, payload jsonb NOT NULL"
        )

    async def upsert(self, svc: ServiceConfig) -> None:
        await self._ensure_table()
        await self._db.execute(
            f"""
            INSERT INTO {_TABLE} (name, payload) VALUES ($1, $2::jsonb)
            ON CONFLICT (name) DO UPDATE SET payload = excluded.payload
            """,
            svc.name,
            to_json(service_to_payload(svc)),
        )

    async def list_all(self) -> list[ServiceConfig]:
        await self._ensure_table()
        rows = await self._db.fetch(f"SELECT payload FROM {_TABLE} ORDER BY name")
        return [payload_to_service(json.loads(r["payload"])) for r in rows]
