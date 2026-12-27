from __future__ import annotations

from server.config import ServiceConfig
from server.store.common import payload_to_service, service_point_id, service_to_payload
from server.store.milvus.convert import from_payload, to_payload
from server.store.milvus.database import Database, Where

_COLLECTION = "service_registry"
# Milvus requires a vector field with at least 2 dimensions. Nothing searches it.
_DUMMY_VECTOR = [1.0, 0.0]


class MilvusServiceRegistry:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def _ensure_collection(self) -> None:
        await self._db.ensure_collection(_COLLECTION, len(_DUMMY_VECTOR))

    async def upsert(self, svc: ServiceConfig) -> None:
        await self._ensure_collection()
        row = {
            "id": service_point_id(svc.name),
            "payload": to_payload(service_to_payload(svc)),
            "dense": _DUMMY_VECTOR,
        }
        await self._db.upsert(_COLLECTION, [row])

    async def list_all(self) -> list[ServiceConfig]:
        client = await self._db.client()
        if not await client.has_collection(_COLLECTION):
            return []
        rows = await self._db.query(_COLLECTION, Where().raw('id != ""'), ["payload"])
        return [payload_to_service(from_payload(r["payload"])) for r in rows]
