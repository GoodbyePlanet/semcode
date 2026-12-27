"""Conversions between semcode's neutral types and what PostgreSQL accepts."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import Any

from pgvector import SparseVector as PgSparseVector

from server.store.base import SparseVector

# sparsevec limits (SPARSEVEC_MAX_DIM and SPARSEVEC_MAX_NNZ in pgvector's source).
SPARSE_DIMENSIONS = 1_000_000_000
_SPARSE_MAX_ENTRIES = 16_000

# Same as the PREFIX tokenizer settings of the Qdrant backend's text index.
_MIN_TOKEN_LEN = 2
_MAX_TOKEN_LEN = 30


def to_sparsevec(vector: SparseVector) -> PgSparseVector:
    """Fit BM25 token hashes, which reach 2^31, into sparsevec's smaller index range.

    Two tokens that land on one index have their weights added up. That applies to
    stored and query vectors alike, so matching tokens always still match.
    """
    weights: defaultdict[int, float] = defaultdict(float)
    for index, value in zip(vector.indices, vector.values, strict=True):
        weights[index % SPARSE_DIMENSIONS] += value
    entries = [(i, v) for i, v in weights.items() if v]
    if len(entries) > _SPARSE_MAX_ENTRIES:
        entries.sort(key=lambda e: e[1], reverse=True)
        entries = entries[:_SPARSE_MAX_ENTRIES]
    return PgSparseVector(dict(entries), SPARSE_DIMENSIONS)


def clean_text(text: str) -> str:
    """Drop what PostgreSQL can't store: NUL characters and unpaired surrogates."""
    return text.replace("\x00", "").encode("utf-8", "ignore").decode("utf-8")


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        return clean_text(value)
    if isinstance(value, dict):
        return {_clean(k): _clean(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_clean(v) for v in value]
    return value


def to_json(payload: dict[str, Any]) -> str:
    return json.dumps(_clean(payload), ensure_ascii=False)


def name_tokens(text: str) -> list[str]:
    """Split text the way Qdrant's PREFIX tokenizer does."""
    words = re.findall(r"[^\W_]+", clean_text(text).lower())
    return list(
        dict.fromkeys(w[:_MAX_TOKEN_LEN] for w in words if len(w) >= _MIN_TOKEN_LEN)
    )


def prefix_tsquery(text: str) -> str | None:
    """A tsquery matching names with a token starting with every word of `text`.

    Tokens are purely alphanumeric, so none can carry tsquery syntax.
    """
    return " & ".join(f"'{t}':*" for t in name_tokens(text)) or None


def like_literal(text: str) -> str:
    """Escape LIKE wildcards so `text` only matches itself."""
    return re.sub(r"([\\%_])", r"\\\1", clean_text(text))
