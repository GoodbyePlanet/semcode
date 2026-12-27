from __future__ import annotations

import contextlib

import pytest

from server.store.base import Stores
from server.store.common import FUZZY_MATCH_LIMIT
from server.store.factory import build_stores
from tests.store_contract.helpers import (
    DIMENSIONS,
    add,
    dense,
    names,
    sparse,
    symbol,
)

pytestmark = pytest.mark.integration


# --- Setup ---------------------------------------------------------------------------


async def test_ensure_collection_can_run_again_without_losing_data(
    stores: Stores,
) -> None:
    await add(stores.symbols, symbol())

    await stores.symbols.ensure_collection()

    assert await stores.symbols.get_indexed_services() == ["billing"]


async def test_ensure_collection_rejects_other_dimensions(stores: Stores) -> None:
    other = build_stores(DIMENSIONS + 1)
    try:
        with pytest.raises(RuntimeError, match="EMBEDDINGS_PROVIDER"):
            await other.symbols.ensure_collection()
        with pytest.raises(RuntimeError, match="EMBEDDINGS_PROVIDER"):
            await other.commits.ensure_collection()
    finally:
        await other.close()


async def test_collection_info(stores: Stores) -> None:
    await add(stores.symbols, symbol("a"), symbol("b"))

    info = await stores.symbols.collection_info()

    assert info["total_vectors"] == 2
    assert info["vector_size"] == DIMENSIONS
    assert info["collection"]
    assert info["status"]


async def test_empty_store(stores: Stores) -> None:
    store = stores.symbols

    assert await store.search(dense(), sparse()) == []
    assert await store.find_by_name("order") == []
    assert await store.find_by_name("order", exact=True) == []
    assert await store.get_service_stats() == []
    assert await store.get_indexed_services() == []
    assert await store.get_indexed_file_hashes("billing") == {}
    assert await store.get_point_ids_by_file("billing", "billing/orders.py") == set()
    assert await store.get_file_info("billing/orders.py") is None


# --- Writes --------------------------------------------------------------------------


async def test_upsert_returns_stable_ids_in_input_order(stores: Stores) -> None:
    first = await add(stores.symbols, symbol("a"), symbol("b"))
    again = await add(stores.symbols, symbol("b"), symbol("a"))

    assert len(set(first)) == 2
    assert again == first[::-1]


async def test_upsert_nothing(stores: Stores) -> None:
    assert await stores.symbols.upsert_chunks([], [], []) == []


async def test_upsert_replaces_payload_and_vectors(stores: Stores) -> None:
    store = stores.symbols
    old = symbol("a", file_hash="old", docstring="gone after the update")
    await store.upsert_chunks([old], [dense()], [sparse({1: 1.0})])

    new = symbol("a", file_hash="new")
    await store.upsert_chunks([new], [dense()], [sparse({2: 1.0})])

    (hit,) = await store.search(dense(), sparse({2: 1.0}))
    assert hit.payload == new
    assert hit.score == pytest.approx(1.0)
    (hit,) = await store.search(dense(), sparse({1: 1.0}))
    assert hit.score == pytest.approx(0.5)  # dense only: the old tokens are gone


async def test_upsert_keeps_the_last_of_two_chunks_with_one_id(
    stores: Stores,
) -> None:
    """Two overloads on one line share an id, so one batch can repeat it."""
    ids = await add(stores.symbols, symbol(source="first"), symbol(source="last"))

    assert ids[0] == ids[1]
    hits = await stores.symbols.find_by_name("placeOrder", exact=True)
    assert [h.payload["source"] for h in hits] == ["last"]


async def test_payload_round_trip(stores: Stores) -> None:
    payload = symbol(
        source="s = 'žluťoučký 🐎 \"quoted\" \\ back'\n\tend",
        annotations=["@Get", "@Auth"],
        props={"nested": {"deep": [1, 2.5, None, True]}},
        parent_name=None,
    )
    (point_id,) = await add(stores.symbols, payload)

    (by_name,) = await stores.symbols.find_by_name("placeOrder", exact=True)
    (by_search,) = await stores.symbols.search(dense(), sparse())

    assert by_name.payload == by_search.payload == payload
    assert by_name.id == by_search.id == point_id


async def test_source_with_nul_byte_is_stored(stores: Stores) -> None:
    """Backends that can't store NUL may drop it, but must not reject the chunk."""
    await add(stores.symbols, symbol(source="a\x00b"))

    (hit,) = await stores.symbols.find_by_name("placeOrder", exact=True)
    assert hit.payload["source"].replace("\x00", "") == "ab"


async def test_very_long_name_is_stored(stores: Stores) -> None:
    """CSS selector lists and headings become names of any length."""
    name = " ".join(f"heading{i * 7919}" for i in range(1000))
    await add(stores.symbols, symbol(name))

    (hit,) = await stores.symbols.find_by_name("heading7919")
    assert hit.payload["symbol_name"][:1000] == name[:1000]


async def test_very_long_source_is_stored(stores: Stores) -> None:
    """Backends with a size limit may truncate the source, but keep its start."""
    source = "".join(f"line {i} ž\n" for i in range(14_000))
    await add(stores.symbols, symbol(source=source))

    (hit,) = await stores.symbols.find_by_name("placeOrder", exact=True)
    assert hit.payload["source"][:10_000] == source[:10_000]
    assert hit.payload["file_hash"] == "hash-1"


# --- Deletes and per-file lookups ------------------------------------------------------


async def test_delete_by_ids(stores: Stores) -> None:
    keep, drop = await add(stores.symbols, symbol("keep"), symbol("drop"))

    await stores.symbols.delete_by_ids([])
    await stores.symbols.delete_by_ids([drop])

    ids = await stores.symbols.get_point_ids_by_file("billing", "billing/orders.py")
    assert ids == {keep}


async def test_delete_by_file_and_service_leave_the_rest(stores: Stores) -> None:
    store = stores.symbols
    await add(
        store,
        symbol(file_path="a.py", file_hash="ha"),
        symbol(file_path="b.py", file_hash="hb"),
        symbol(file_path="a.py", file_hash="other", service="shipping"),
    )
    assert await store.get_indexed_file_hashes("billing") == {
        "a.py": "ha",
        "b.py": "hb",
    }

    await store.delete_by_file("billing", "a.py")
    assert await store.get_indexed_file_hashes("billing") == {"b.py": "hb"}
    assert await store.get_indexed_file_hashes("shipping") == {"a.py": "other"}

    await store.delete_by_service("billing")
    assert await store.get_indexed_services() == ["shipping"]


async def test_delete_with_an_empty_name_does_not_widen(stores: Stores) -> None:
    await add(stores.symbols, symbol())

    with contextlib.suppress(Exception):
        await stores.symbols.delete_by_file("", "billing/orders.py")
    with contextlib.suppress(Exception):
        await stores.symbols.delete_by_service("")

    assert await stores.symbols.get_indexed_services() == ["billing"]


async def test_get_file_info(stores: Stores) -> None:
    await add(stores.symbols, symbol())

    info = await stores.symbols.get_file_info("billing/orders.py")

    assert info == {"service": "billing", "file_hash": "hash-1"}


async def test_service_stats(stores: Stores) -> None:
    await add(
        stores.symbols,
        symbol("a", indexed_at="2026-01-01T00:00:00+00:00"),
        symbol("b", indexed_at="2026-03-01T00:00:00+00:00"),
        symbol("c", file_path="billing/x.go", language="go"),
        symbol("d", service="shipping"),
    )

    stats = {s["service"]: s for s in await stores.symbols.get_service_stats()}

    assert set(stats) == {"billing", "shipping"}
    billing = stats["billing"]
    assert (billing["chunk_count"], billing["file_count"]) == (3, 2)
    assert sorted(billing["languages"]) == ["go", "python"]
    assert billing["last_indexed"] == "2026-03-01T00:00:00+00:00"


async def test_reads_are_complete_beyond_one_page(stores: Stores) -> None:
    store = stores.symbols
    count = 1100  # Qdrant pages these reads by 1,000
    ids = await add(store, *(symbol("f", start_line=i) for i in range(count)))
    other = [
        symbol(file_path=f"billing/{i}.py", file_hash=str(i)) for i in range(count)
    ]
    await add(store, *other)

    found = await store.get_point_ids_by_file("billing", "billing/orders.py")
    assert found == set(ids)
    assert len(await store.get_indexed_file_hashes("billing")) == count + 1
    (stats,) = await store.get_service_stats()
    assert (stats["chunk_count"], stats["file_count"]) == (2 * count, count + 1)


# --- Name lookup -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("placeOrder", {"placeOrder"}),
        ("PLACEORDER", {"placeOrder"}),
        ("Ord", {"placeOrder", "OrderService"}),  # start of a subword
        ("place order", {"placeOrder"}),  # every word must match
        ("place service", set()),
        ("WebAuth", {"GetWebAuthnSession"}),  # spans subwords
        ("get_user", {"get_user_by_id"}),
        ("rder", {"placeOrder", "OrderService"}),  # inside a subword
        ("RDER", {"placeOrder", "OrderService"}),
        ("x order", {"placeOrder", "OrderService"}),  # one-letter words are ignored
        ("O", {"placeOrder", "OrderService", "GetWebAuthnSession"}),
        ("missing", set()),
    ],
)
async def test_find_by_name_partial(
    stores: Stores, query: str, expected: set[str]
) -> None:
    await add(
        stores.symbols,
        *map(
            symbol,
            ["placeOrder", "OrderService", "GetWebAuthnSession", "get_user_by_id"],
        ),
    )

    assert set(names(await stores.symbols.find_by_name(query))) == expected


@pytest.mark.parametrize(
    "query", ["%", "ord%", "o_der", "' OR 1=1 --", "a & !b | c:*", "\\"]
)
async def test_find_by_name_treats_query_syntax_as_text(
    stores: Stores, query: str
) -> None:
    await add(stores.symbols, symbol("xorderx"))

    assert await stores.symbols.find_by_name(query) == []
    assert await stores.symbols.find_by_name(query, exact=True) == []


async def test_find_by_name_exact_is_case_sensitive(stores: Stores) -> None:
    await add(stores.symbols, symbol("Order"), symbol("order"), symbol("OrderService"))

    assert names(await stores.symbols.find_by_name("Order", exact=True)) == ["Order"]


async def test_find_by_name_ranks_exact_then_prefix(stores: Stores) -> None:
    await add(
        stores.symbols, symbol("findOrderById"), symbol("OrderService"), symbol("Order")
    )

    hits = await stores.symbols.find_by_name("order")

    assert names(hits) == ["Order", "OrderService", "findOrderById"]


@pytest.mark.parametrize(
    ("query", "exact"), [("placeOrder", True), ("Ord", False), ("rder", False)]
)
@pytest.mark.parametrize(
    ("field", "value"),
    [("service", "shipping"), ("symbol_type", "class"), ("chunk_tier", "method")],
)
async def test_find_by_name_filters(
    stores: Stores, query: str, exact: bool, field: str, value: str
) -> None:
    match = symbol(start_line=2, **{field: value})
    await add(stores.symbols, symbol(), match)

    assert len(await stores.symbols.find_by_name(query, exact=exact)) == 2
    hits = await stores.symbols.find_by_name(query, exact=exact, **{field: value})
    assert [h.payload for h in hits] == [match]


async def test_find_by_name_fragment_with_a_wildcard_character(
    stores: Stores,
) -> None:
    await add(stores.symbols, symbol("get_user"), symbol("getXuser"), symbol("user"))

    assert names(await stores.symbols.find_by_name("t_u")) == ["get_user"]


async def test_find_by_name_caps_partial_matches(stores: Stores) -> None:
    many = [symbol(f"order{i}") for i in range(FUZZY_MATCH_LIMIT + 10)]
    await add(stores.symbols, *many)

    assert len(await stores.symbols.find_by_name("ord")) == FUZZY_MATCH_LIMIT
