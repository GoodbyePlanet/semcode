"""Conversions between semcode's neutral types and what Milvus accepts."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from typing import Any

from server.store.base import SparseVector

# Bytes a VARCHAR value, or one element of a VARCHAR array, can hold.
MAX_VARCHAR = 65_535

# Upserts are split so that none comes near Milvus's 64 MB request limit.
_BATCH_ROWS = 256
_BATCH_PAYLOAD_BYTES = 8_000_000

# Characters with a meaning in a LIKE pattern or string literal, and their stand-ins from
# Unicode's private use area.
_SPECIAL = str.maketrans({"%": "\ue000", "_": "\ue001", "\\": "\ue002", '"': "\ue003"})


def to_varchar(value: str | None) -> str:
    """Text for a VARCHAR field: no unpaired surrogates, cut to what fits."""
    data = (value or "").encode("utf-8", "ignore")[:MAX_VARCHAR]
    return data.decode("utf-8", "ignore")


def to_payload(payload: dict[str, Any]) -> list[str]:
    """Serialize a payload into pieces for a VARCHAR array.

    A Milvus JSON field holds 64 KB, which large symbols and diffs exceed. The text is
    pure ASCII, so cutting it by characters also cuts it by bytes.
    """
    text = json.dumps(payload)
    return [text[i : i + MAX_VARCHAR] for i in range(0, len(text), MAX_VARCHAR)]


def from_payload(pieces: list[str]) -> dict[str, Any]:
    return json.loads("".join(pieces))


def to_sparse(vector: SparseVector) -> dict[int, float]:
    return {i: v for i, v in zip(vector.indices, vector.values, strict=True) if v}


def searchable(name: str) -> str:
    """The form in which names are stored for, and looked up by, substring search.

    Special characters are replaced instead of escaped, so the result can be put into a
    LIKE pattern as is. That matters because Milvus 2.6 can't bind LIKE patterns as
    parameters, and mishandled an escaped `%` when tested on 2.6.2.
    """
    return re.sub(r"[\x00-\x1f\x7f]", " ", to_varchar(name.lower().translate(_SPECIAL)))


def batches(rows: list[dict[str, Any]]) -> Iterator[list[dict[str, Any]]]:
    """Split rows into upsert requests, keeping only the last row of each id.

    Two symbols on one line can share an id, and Milvus 3 rejects a request that
    contains an id twice.
    """
    batch: list[dict[str, Any]] = []
    size = 0
    for row in {r["id"]: r for r in rows}.values():
        row_size = sum(map(len, row["payload"]))
        if batch and (
            len(batch) >= _BATCH_ROWS or size + row_size > _BATCH_PAYLOAD_BYTES
        ):
            yield batch
            batch, size = [], 0
        batch.append(row)
        size += row_size
    if batch:
        yield batch
