from __future__ import annotations

from qdrant_client import AsyncQdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams

from server.config import ServiceConfig
from server.store.common import (
    payload_to_service,
    service_point_id,
    service_to_payload,
)

_COLLECTION = "service_registry"


class QdrantServiceRegistry:
    def __init__(self, client: AsyncQdrantClient) -> None:
        self._client = client

    async def ensure_collection(self) -> None:
        if not await self._client.collection_exists(_COLLECTION):
            await self._client.create_collection(
                collection_name=_COLLECTION,
                vectors_config=VectorParams(size=1, distance=Distance.COSINE),
            )

    async def upsert(self, svc: ServiceConfig) -> None:
        await self.ensure_collection()
        await self._client.upsert(
            collection_name=_COLLECTION,
            points=[
                PointStruct(
                    id=service_point_id(svc.name),
                    vector=[0.0],
                    payload=service_to_payload(svc),
                )
            ],
        )

    async def list_all(self) -> list[ServiceConfig]:
        if not await self._client.collection_exists(_COLLECTION):
            return []

        services: list[ServiceConfig] = []
        offset = None
        while True:
            results, offset = await self._client.scroll(
                collection_name=_COLLECTION,
                limit=1000,
                offset=offset,
                with_payload=True,
                with_vectors=False,
            )
            services.extend(payload_to_service(point.payload) for point in results)
            if offset is None:
                break
        return services
