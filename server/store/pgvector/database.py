from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from urllib.parse import parse_qs, urlsplit

import asyncpg
from pgvector.asyncpg import register_vector

from server.config import settings
from server.store.common import WRITE_CONCURRENCY, is_cleartext_remote

logger = logging.getLogger(__name__)

# Iterative index scans, which filtered search relies on, appeared in 0.8.0.
_MIN_VERSION = (0, 8, 0)
# 0.8.3 and 0.8.4 fixed HNSW index corruption when inserts overlap with vacuum.
_SAFE_VERSION = (0, 8, 4)

_EXTENSIONS = ("vector", "pg_trgm")
# Held while creating extensions and tables, so replicas can start at the same time.
_DDL_LOCK = 0x73656D636F6465  # "semcode"

# Longest index suffix added to a table name; PostgreSQL cuts names at 63 bytes.
_MAX_TABLE_NAME_BYTES = 63 - len("_embedding_idx")

# Candidates an HNSW scan keeps, the same as Qdrant uses here. pgvector's default of 40
# missed about 20% of the true top 10 in a test with 8,000 random vectors; 128 missed 2%.
_MIN_EF_SEARCH = 128
_MAX_EF_SEARCH = 1000

_HALFVEC_ABOVE = 2000
_MAX_DIMENSIONS = 4000


def quote_table(name: str) -> str:
    """Quote a configured table name for use in SQL."""
    size = len(name.encode())
    if not 0 < size <= _MAX_TABLE_NAME_BYTES or "\x00" in name:
        raise ValueError(
            f"Invalid table name {name!r}: must be 1 to {_MAX_TABLE_NAME_BYTES} bytes."
        )
    return _quote(name)


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def vector_type(dimensions: int) -> str:
    """The smallest-loss column type whose HNSW index supports `dimensions`."""
    if dimensions > _MAX_DIMENSIONS:
        raise RuntimeError(
            f"The configured embedding provider produces vectors of size {dimensions}, "
            f"but pgvector can index at most {_MAX_DIMENSIONS}. Configure fewer "
            "dimensions or use another VECTOR_STORE."
        )
    return "halfvec" if dimensions > _HALFVEC_ABOVE else "vector"


def _sends_password_in_cleartext(dsn: str) -> bool:
    parts = urlsplit(dsn)
    query = parse_qs(parts.query)
    if not (parts.password or "password" in query):
        return False
    # Anything weaker, including the default `prefer`, may fall back to no TLS.
    if query.get("sslmode", [""])[-1] in {"require", "verify-ca", "verify-full"}:
        return False
    return is_cleartext_remote(f"http://{parts.netloc.rpartition('@')[2]}")


def _parse_version(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", version)[:3])


def _check_version(version: str) -> None:
    parsed = _parse_version(version)
    if parsed < _MIN_VERSION:
        raise RuntimeError(
            f"pgvector {version} is too old: semcode needs 0.8.0 or later. Upgrade the "
            "extension, then run ALTER EXTENSION vector UPDATE."
        )
    if parsed < _SAFE_VERSION:
        logger.warning(
            "pgvector %s can corrupt HNSW indexes when indexing overlaps with vacuum. "
            "Upgrade to 0.8.4 or later when your PostgreSQL provider offers it.",
            version,
        )


class Database:
    """The connection pool all stores share, opened on first use."""

    def __init__(self) -> None:
        if settings.pgvector_dsn is None:
            raise RuntimeError("VECTOR_STORE=pgvector needs PGVECTOR_DSN to be set.")
        self._dsn = settings.pgvector_dsn.get_secret_value()
        self._pool: asyncpg.Pool | None = None
        self._lock = asyncio.Lock()
        if _sends_password_in_cleartext(self._dsn):
            logger.warning(
                "PGVECTOR_DSN has a password for a non-local host without "
                "sslmode=require (or stricter), so the connection may not be encrypted."
            )

    async def pool(self) -> asyncpg.Pool:
        async with self._lock:
            if self._pool is None:
                self._pool = await self._open()
            return self._pool

    async def _open(self) -> asyncpg.Pool:
        options = {}
        if not settings.pgvector_prepared_statements:
            options["statement_cache_size"] = 0

        # The vector types must exist before the pool can register codecs for them.
        conn = await asyncpg.connect(self._dsn, **options)
        try:
            schema = await self._ensure_extensions(conn)
        finally:
            await conn.close()

        async def init(conn: asyncpg.Connection) -> None:
            await register_vector(conn, schema=schema)

        return await asyncpg.create_pool(
            self._dsn,
            min_size=1,
            # Room for searches while an indexing run uses its full write concurrency.
            max_size=WRITE_CONCURRENCY + 6,
            init=init,
            **options,
        )

    async def _ensure_extensions(self, conn: asyncpg.Connection) -> str:
        """Create missing extensions and return the schema pgvector lives in."""
        installed = await self._installed_extensions(conn)
        if missing := [e for e in _EXTENSIONS if e not in installed]:
            async with conn.transaction():
                await conn.execute("SELECT pg_advisory_xact_lock($1)", _DDL_LOCK)
                for extension in missing:
                    await conn.execute(f"CREATE EXTENSION IF NOT EXISTS {extension}")
            installed = await self._installed_extensions(conn)
        version, schema = installed["vector"]
        _check_version(version)
        return schema

    @staticmethod
    async def _installed_extensions(
        conn: asyncpg.Connection,
    ) -> dict[str, tuple[str, str]]:
        rows = await conn.fetch(
            """
            SELECT e.extname, e.extversion, n.nspname
            FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace
            WHERE e.extname = ANY($1::text[])
            """,
            list(_EXTENSIONS),
        )
        return {r["extname"]: (r["extversion"], r["nspname"]) for r in rows}

    async def ensure_table(
        self, name: str, columns: str, indexes: dict[str, str] | None = None
    ) -> None:
        """Create a table and its indexes (suffix -> definition) where missing."""
        table = quote_table(name)
        names = {
            f"{name}_{suffix}_idx": spec for suffix, spec in (indexes or {}).items()
        }
        pool = await self.pool()
        # CREATE INDEX waits for running writes even if the index exists, so look first.
        if await self._table_is_complete(pool, table, set(names)):
            return
        async with pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1)", _DDL_LOCK)
            await conn.execute(f"CREATE TABLE IF NOT EXISTS {table} ({columns})")
            for index, spec in names.items():
                await conn.execute(
                    f"CREATE INDEX IF NOT EXISTS {_quote(index)} ON {table} USING {spec}"
                )

    @staticmethod
    async def _table_is_complete(
        pool: asyncpg.Pool, table: str, indexes: set[str]
    ) -> bool:
        rows = await pool.fetch(
            """
            SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
            WHERE i.indrelid = to_regclass($1)
            """,
            table,
        )
        # Every table has a primary key, so a missing table is the only empty case.
        return bool(rows) and indexes <= {r["relname"] for r in rows}

    async def validate_dimensions(self, name: str, dimensions: int) -> None:
        pool = await self.pool()
        actual = await pool.fetchval(
            """
            SELECT atttypmod FROM pg_attribute
            WHERE attrelid = to_regclass($1) AND attname = 'embedding'
            """,
            quote_table(name),
        )
        if actual != dimensions:
            raise RuntimeError(
                f"PostgreSQL table {name!r} was created with vector size {actual}, but "
                "the configured embedding provider produces vectors of size "
                f"{dimensions}. Either revert EMBEDDINGS_PROVIDER to the original "
                "setting, or drop the table (this deletes the existing index) and "
                "reindex."
            )

    @asynccontextmanager
    async def vector_search(self, candidates: int) -> AsyncIterator[asyncpg.Connection]:
        """A connection set up to get `candidates` rows from a filtered HNSW scan."""
        pool = await self.pool()
        async with pool.acquire() as conn, conn.transaction(readonly=True):
            # Transaction-local, so this also works behind PgBouncer. Without iterative
            # scans, a filter that rejects the nearest rows would leave too few results.
            await conn.execute(
                """
                SELECT set_config('hnsw.iterative_scan', 'relaxed_order', true),
                       set_config('hnsw.ef_search', $1, true)
                """,
                str(min(max(candidates, _MIN_EF_SEARCH), _MAX_EF_SEARCH)),
            )
            yield conn

    async def execute(self, query: str, *args: object) -> None:
        await (await self.pool()).execute(query, *args)

    async def executemany(self, query: str, rows: Sequence[Sequence[object]]) -> None:
        """Run a statement for every row, in order and all-or-nothing."""
        if rows:
            await (await self.pool()).executemany(query, rows)

    async def fetch(self, query: str, *args: object) -> list[asyncpg.Record]:
        return await (await self.pool()).fetch(query, *args)

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
