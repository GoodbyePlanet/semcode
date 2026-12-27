from __future__ import annotations

from typing import Any

from server.embeddings.code_tokenizer import symbol_name_tokens
from server.store.base import SearchHit, SparseVector, SymbolStore
from server.store.common import SYMBOL_TOKENS_FIELD

DIMENSIONS = 4
TOKEN = 7  # the sparse index most tests query for


def symbol(name: str = "placeOrder", **overrides: Any) -> dict[str, Any]:
    payload = {
        "symbol_name": name,
        SYMBOL_TOKENS_FIELD: symbol_name_tokens(name),
        "symbol_type": "function",
        "language": "python",
        "service": "billing",
        "file_path": "billing/orders.py",
        "file_hash": "hash-1",
        "start_line": 1,
        "end_line": 2,
        "source": f"def {name}(): ...",
        "chunk_tier": "class",
        "parent_name": None,
        "indexed_at": "2026-01-01T00:00:00+00:00",
    }
    return payload | overrides


def dense(closeness: int = 0) -> list[float]:
    """A vector whose cosine similarity to `dense()` drops as `closeness` grows."""
    return [1.0, closeness * 0.1, 0.0, 0.0]


def sparse(weights: dict[int, float] | None = None) -> SparseVector:
    weights = {TOKEN: 1.0} if weights is None else weights
    return SparseVector(indices=list(weights), values=list(weights.values()))


async def add(store: SymbolStore, *chunks: dict[str, Any]) -> list[str]:
    """Store chunks whose vectors don't matter to the test."""
    return await store.upsert_chunks(
        list(chunks), [dense()] * len(chunks), [sparse()] * len(chunks)
    )


def names(hits: list[SearchHit]) -> list[str]:
    return [h.payload["symbol_name"] for h in hits]


def commit(sha: str, **overrides: Any) -> dict[str, Any]:
    payload = {
        "sha": sha,
        "service": "billing",
        "message": f"commit {sha}",
        "author_name": "Ada",
        "files": [],
        "has_diff": False,
        "diff_truncated": False,
    }
    return payload | overrides
