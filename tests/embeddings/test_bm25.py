from __future__ import annotations

from server.embeddings.bm25 import BM25SparseProvider


async def test_weights_are_floats() -> None:
    """fastembed returns integer query weights, which pymilvus rejects."""
    provider = BM25SparseProvider()

    vectors = [
        await provider.embed_query("parse http headers"),
        *await provider.embed_batch(["def parse_headers(raw): ..."]),
    ]

    assert all(v.values and {type(w) for w in v.values} == {float} for v in vectors)
