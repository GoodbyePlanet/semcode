"""Hybrid search must rank, and score, the same on every backend.

With RRF_K = 2 a result contributes 1/2, 1/3, 1/4, ... for being 1st, 2nd, 3rd in the
dense or the keyword list.
"""

from __future__ import annotations

import pytest

from server.embeddings.bm25 import get_sparse_embedding_provider
from server.store.base import SparseVector, Stores
from tests.store_contract.helpers import TOKEN, dense, names, sparse, symbol

pytestmark = pytest.mark.integration


async def _index(
    stores: Stores, *entries: tuple[str, int, dict[int, float]], **payload: str
) -> None:
    """Store (name, dense closeness, sparse weights) entries."""
    await stores.symbols.upsert_chunks(
        [symbol(name, **payload) for name, _, _ in entries],
        [dense(closeness) for _, closeness, _ in entries],
        [sparse(weights) for _, _, weights in entries],
    )


async def test_fuses_dense_and_keyword_ranks(stores: Stores) -> None:
    await _index(
        stores,
        ("dense1_kw3", 0, {TOKEN: 1.0}),
        ("dense2_kw1", 1, {TOKEN: 3.0}),
        ("dense3_kw2", 2, {TOKEN: 2.0}),
        ("dense4_only", 3, {99: 5.0}),
    )

    hits = await stores.symbols.search(dense(), sparse())

    assert names(hits) == ["dense2_kw1", "dense1_kw3", "dense3_kw2", "dense4_only"]
    assert [h.score for h in hits] == pytest.approx(
        [1 / 2 + 1 / 3, 1 / 2 + 1 / 4, 1 / 3 + 1 / 4, 1 / 5]
    )


async def test_keyword_score_is_a_plain_dot_product(stores: Stores) -> None:
    """No IDF: a common token with a high weight beats a rare one with a low weight."""
    common, rare = 1, 2
    fillers = [(f"filler{i}", 3 + i, {common: 0.1}) for i in range(20)]
    await _index(
        stores, ("common", 0, {common: 2.0}), ("rare", 1, {rare: 1.0}), *fillers
    )

    hits = await stores.symbols.search(dense(), sparse({common: 1.0, rare: 1.0}))

    assert names(hits)[:2] == ["common", "rare"]
    assert [h.score for h in hits[:2]] == pytest.approx([1.0, 2 / 3])


async def test_query_weights_and_large_token_ids(stores: Stores) -> None:
    """Token ids are 31-bit hashes; two that differ only up high must not mix."""
    a, b = 2_146_418_222, 1_146_418_223
    await _index(stores, ("a", 0, {a: 1.0}), ("b", 1, {b: 1.0}))

    hits = await stores.symbols.search(dense(), sparse({a: 1.0, b: 5.0}))
    assert {h.payload["symbol_name"]: h.score for h in hits} == pytest.approx(
        {"a": 1 / 2 + 1 / 3, "b": 1 / 3 + 1 / 2}
    )

    hits = await stores.symbols.search(dense(), sparse({b: 1.0}))
    assert {h.payload["symbol_name"]: h.score for h in hits} == pytest.approx(
        {"a": 1 / 2, "b": 1 / 3 + 1 / 2}
    )


async def test_symbol_with_many_tokens(stores: Stores) -> None:
    """Real symbols reach over 1,000 distinct tokens."""
    await _index(stores, ("big", 0, {i: 1.0 for i in range(1, 1501)}))

    (hit,) = await stores.symbols.search(dense(), sparse({1500: 1.0}))

    assert hit.score == pytest.approx(1.0)


@pytest.mark.parametrize("query", [SparseVector([], []), sparse({12345: 1.0})])
async def test_query_without_keyword_matches_uses_dense_only(
    stores: Stores, query: SparseVector
) -> None:
    """Stopword-only queries have no tokens; unmatched symbols get no keyword rank."""
    await _index(stores, ("near", 0, {TOKEN: 1.0}), ("far", 5, {TOKEN: 9.0}))

    hits = await stores.symbols.search(dense(), query)

    assert names(hits) == ["near", "far"]
    assert [h.score for h in hits] == pytest.approx([1 / 2, 1 / 3])


async def test_real_bm25_vectors(stores: Stores) -> None:
    bm25 = get_sparse_embedding_provider()
    texts = ["def parse_headers(raw): ...", "class RetryPolicy: ..."]
    await stores.symbols.upsert_chunks(
        [symbol("parse_headers"), symbol("RetryPolicy")],
        [dense(0), dense(1)],
        await bm25.embed_batch(texts),
    )

    hits = await stores.symbols.search(dense(), await bm25.embed_query("retry policy"))
    assert names(hits) == ["RetryPolicy", "parse_headers"]
    assert [h.score for h in hits] == pytest.approx([1 / 3 + 1 / 2, 1 / 2])

    hits = await stores.symbols.search(dense(), await bm25.embed_query("the"))
    assert names(hits) == ["parse_headers", "RetryPolicy"]


async def test_symbol_without_tokens_is_still_found(stores: Stores) -> None:
    await _index(stores, ("empty", 0, {}))

    (hit,) = await stores.symbols.search(dense(), sparse())

    assert hit.score == pytest.approx(0.5)


async def test_each_list_is_cut_at_twice_the_limit(stores: Stores) -> None:
    await _index(
        stores,
        ("best", 0, {TOKEN: 2.0}),
        ("d2", 1, {99: 1.0}),
        ("d3", 2, {99: 1.0}),
        ("d4", 3, {99: 1.0}),
        ("dense5_kw1", 4, {TOKEN: 3.0}),
    )

    hits = await stores.symbols.search(dense(), sparse(), limit=2)

    assert names(hits) == ["best", "dense5_kw1"]
    # 5th in the dense list is past the cut, so only the keyword rank counts.
    assert [h.score for h in hits] == pytest.approx([1 / 2 + 1 / 3, 1 / 2])


@pytest.mark.parametrize(
    ("field", "value"), [("service", "shipping"), ("chunk_tier", "method")]
)
async def test_filters_apply_before_ranking(
    stores: Stores, field: str, value: str
) -> None:
    """Better matches outside the filter must not use up the candidates."""
    noise = [(f"noise{i}", 0, {TOKEN: 9.0}) for i in range(100)]
    await _index(stores, *noise)
    await _index(
        stores, ("x", 5, {TOKEN: 2.0}), ("y", 6, {TOKEN: 1.0}), **{field: value}
    )

    hits = await stores.symbols.search(dense(), sparse(), limit=2, **{field: value})

    assert names(hits) == ["x", "y"]
    assert [h.score for h in hits] == pytest.approx([1.0, 2 / 3])


async def test_filters_combine(stores: Stores) -> None:
    await _index(stores, ("a", 0, {TOKEN: 1.0}), service="s1", chunk_tier="class")
    await _index(stores, ("b", 0, {TOKEN: 1.0}), service="s1", chunk_tier="method")
    await _index(stores, ("c", 0, {TOKEN: 1.0}), service="s2", chunk_tier="method")

    hits = await stores.symbols.search(
        dense(), sparse(), service="s1", chunk_tier="method"
    )

    assert names(hits) == ["b"]
