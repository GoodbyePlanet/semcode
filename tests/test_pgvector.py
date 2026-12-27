"""pgvector backend logic that needs no database (see tests/store_contract for the rest)."""

from __future__ import annotations

import json
import logging

import pytest
from pydantic import SecretStr

from server.config import Settings, settings
from server.store.base import SparseVector
from server.store.common import name_tokens
from server.store.factory import build_stores
from server.store.pgvector import database
from server.store.pgvector.convert import (
    SPARSE_DIMENSIONS,
    like_literal,
    prefix_tsquery,
    to_json,
    to_sparsevec,
)

DSN = "postgresql://user:hunter2@{}/db"


def _weights(vector: SparseVector) -> dict[int, float]:
    converted = to_sparsevec(vector)
    return dict(zip(converted.indices(), converted.values(), strict=True))


def test_sparse_indices_are_remapped_and_collisions_added_up() -> None:
    weights = _weights(SparseVector([5, SPARSE_DIMENSIONS + 5, 2**31 - 1], [1, 2, 4]))

    assert weights == {5: 3, (2**31 - 1) % SPARSE_DIMENSIONS: 4}


def test_sparse_drops_zero_weights_and_keeps_the_heaviest_entries() -> None:
    assert _weights(SparseVector([1, 2], [0.0, 1.0])) == {2: 1.0}

    many = SparseVector(list(range(20_000)), [float(i) for i in range(20_000)])
    assert min(_weights(many)) == 4_000


def test_to_json_drops_only_what_postgres_rejects() -> None:
    payload = {"a\x00": ["x\x00y", {"b": "\ud800z"}], "n": 1.5, "t": r"\u0000 ž"}

    assert json.loads(to_json(payload)) == {
        "a": ["xy", {"b": "z"}],
        "n": 1.5,
        "t": r"\u0000 ž",
    }


def test_name_tokens_follow_the_prefix_tokenizer() -> None:
    assert name_tokens("get_User a.b-Card " + "x" * 40) == [
        "get",
        "user",
        "card",
        "x" * 30,
    ]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("place Ord", "'place':* & 'ord':*"),
        ("a' | !b & cd:*", "'cd':*"),
        ("%", None),
        ("", None),
    ],
)
def test_prefix_tsquery(text: str, expected: str | None) -> None:
    assert prefix_tsquery(text) == expected


def test_like_literal_escapes_wildcards() -> None:
    assert like_literal("50%_\\x\x00") == "50\\%\\_\\\\x"


def test_quote_table() -> None:
    assert database.quote_table("my-symbols") == '"my-symbols"'
    assert database.quote_table('a"; DROP TABLE x; --') == '"a""; DROP TABLE x; --"'
    for bad in ("", "x" * 50, "a\x00"):
        with pytest.raises(ValueError, match="Invalid table name"):
            database.quote_table(bad)


@pytest.mark.parametrize(
    ("dimensions", "expected"),
    [(768, "vector"), (2000, "vector"), (2001, "halfvec"), (4000, "halfvec")],
)
def test_vector_type(dimensions: int, expected: str) -> None:
    assert database.vector_type(dimensions) == expected


def test_vector_type_rejects_dimensions_that_cannot_be_indexed() -> None:
    with pytest.raises(RuntimeError, match="at most 4000"):
        database.vector_type(4001)


@pytest.mark.parametrize(
    ("version", "warns"),
    [("0.8.0", True), ("0.8.3", True), ("0.8.4", False), ("0.10.0", False)]
    + [("1.0.0", False), ("1.0", False)],
)
def test_warns_about_versions_with_index_corruption(
    caplog, version: str, warns: bool
) -> None:
    database._check_version(version)

    assert ("corrupt" in caplog.text) is warns


def test_rejects_versions_without_iterative_scans() -> None:
    with pytest.raises(RuntimeError, match=r"0\.8\.0 or later"):
        database._check_version("0.7.4")


@pytest.mark.parametrize(
    ("dsn", "warns"),
    [
        (DSN.format("db.example.com:5432"), True),
        (DSN.format("db.example.com") + "?sslmode=prefer", True),
        (DSN.format("db.example.com") + "?sslmode=verify-full", False),
        (DSN.format("localhost:5432"), False),
        (DSN.format("postgres"), False),
        ("postgresql://user@db.example.com/db", False),
    ],
)
def test_warns_when_password_may_go_over_cleartext(
    monkeypatch: pytest.MonkeyPatch, caplog, dsn: str, warns: bool
) -> None:
    monkeypatch.setattr(settings, "vector_store", "pgvector")
    monkeypatch.setattr(settings, "pgvector_dsn", SecretStr(dsn))

    with caplog.at_level(logging.WARNING):
        build_stores(dimensions=8)

    assert ("sslmode=require" in caplog.text) is warns
    assert "hunter2" not in caplog.text


@pytest.mark.parametrize("dsn", ["", "  "])
def test_dsn_is_required_and_blank_counts_as_unset(
    monkeypatch: pytest.MonkeyPatch, dsn: str
) -> None:
    cfg = Settings(_env_file=None, VECTOR_STORE="pgvector", PGVECTOR_DSN=dsn)
    assert cfg.pgvector_dsn is None
    monkeypatch.setattr(settings, "vector_store", "pgvector")
    monkeypatch.setattr(settings, "pgvector_dsn", None)

    with pytest.raises(RuntimeError, match="PGVECTOR_DSN"):
        build_stores(dimensions=8)


async def test_close_before_first_use(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "vector_store", "pgvector")
    monkeypatch.setattr(settings, "pgvector_dsn", SecretStr(DSN.format("localhost")))

    await build_stores(dimensions=8).close()
