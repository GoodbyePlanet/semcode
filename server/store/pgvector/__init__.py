from __future__ import annotations

from server.store.base import Stores
from server.store.pgvector.commits import PgCommitStore
from server.store.pgvector.database import Database
from server.store.pgvector.registry import PgServiceRegistry
from server.store.pgvector.symbols import PgSymbolStore


def build(dimensions: int) -> Stores:
    db = Database()
    return Stores(
        symbols=PgSymbolStore(db, dimensions),
        commits=PgCommitStore(db, dimensions),
        registry=PgServiceRegistry(db),
        close=db.close,
    )
