from __future__ import annotations

import logging

from server.config import settings
from server.store.base import Stores
from server.store.common import is_cleartext_remote
from server.store.qdrant.client import make_qdrant_client
from server.store.qdrant.commits import QdrantCommitStore
from server.store.qdrant.registry import QdrantServiceRegistry
from server.store.qdrant.symbols import QdrantStore

logger = logging.getLogger(__name__)


def build(dimensions: int) -> Stores:
    if settings.qdrant_api_key is not None and is_cleartext_remote(settings.qdrant_url):
        logger.warning(
            "QDRANT_API_KEY is set but QDRANT_URL (%s) is plain http to a non-local "
            "host, so the key is sent in cleartext. Use https://.",
            settings.qdrant_url,
        )
    client = make_qdrant_client()
    return Stores(
        symbols=QdrantStore(client, dimensions),
        commits=QdrantCommitStore(client, dimensions),
        registry=QdrantServiceRegistry(client),
        close=client.close,
    )
