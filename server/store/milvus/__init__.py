from __future__ import annotations

from server.store.base import Stores
from server.store.milvus.commits import MilvusCommitStore
from server.store.milvus.database import Database
from server.store.milvus.registry import MilvusServiceRegistry
from server.store.milvus.symbols import MilvusSymbolStore


def build(dimensions: int) -> Stores:
    db = Database()
    return Stores(
        symbols=MilvusSymbolStore(db, dimensions),
        commits=MilvusCommitStore(db, dimensions),
        registry=MilvusServiceRegistry(db),
        close=db.close,
    )
