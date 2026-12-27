"""Milvus backend logic that needs no database (see tests/store_contract for the rest)."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any
from unittest.mock import AsyncMock

import pytest
from pydantic import SecretStr

from server.config import Settings, settings
from server.store.base import SparseVector
from server.store.factory import build_stores
from server.store.milvus import database
from server.store.milvus.convert import (
    MAX_VARCHAR,
    batches,
    from_payload,
    searchable,
    to_payload,
    to_sparse,
    to_varchar,
)
from server.store.milvus.database import Database, Where


def _row(row_id: str, payload: str = "{}") -> dict[str, Any]:
    return {"id": row_id, "payload": [payload]}


def test_payload_is_split_into_pieces_that_fit() -> None:
    payload = {"source": "ž\x00\ud800" * 50_000}

    pieces = to_payload(payload)

    assert len(pieces) > 1
    assert all(len(p.encode()) <= MAX_VARCHAR for p in pieces)
    assert from_payload(pieces) == payload


def test_to_varchar_cuts_by_bytes_without_breaking_characters() -> None:
    cut = to_varchar("ž" * 40_000)

    assert cut == "ž" * (MAX_VARCHAR // 2)
    assert to_varchar("a\ud800b") == "ab"
    assert to_varchar(None) == ""


def test_to_sparse_drops_zero_weights() -> None:
    assert to_sparse(SparseVector([1, 2], [0.0, 1.5])) == {2: 1.5}


def test_searchable_leaves_nothing_that_needs_escaping() -> None:
    text = searchable('Get_User" or 1==1 %\\\n')

    assert not set('"\\%_\n') & set(text)
    assert text.startswith("get")
    assert searchable("a_b") != searchable("a%b") != searchable("a b")


def test_batches_keep_the_last_row_of_each_id() -> None:
    ((first, second),) = batches([_row("a", "old"), _row("b"), _row("a", "new")])

    assert (first, second) == (_row("a", "new"), _row("b"))


def test_batches_are_limited_by_count_and_size() -> None:
    assert [len(b) for b in batches([_row(str(i)) for i in range(600)])] == [
        256,
        256,
        88,
    ]
    big = "x" * 5_000_000
    assert [len(b) for b in batches([_row(str(i), big) for i in range(3)])] == [1, 1, 1]
    assert list(batches([])) == []


def test_where_binds_values() -> None:
    where = Where().equals(service='x" or 1==1').equals_if_set(sha=None, tier="")

    assert str(where) == "service == {service}"
    assert where.params == {"service": 'x" or 1==1'}


@pytest.mark.parametrize(
    "version", ["2.6.2", "v2.6.28", "3.0.8", "Milvus 2.6", "cloud"]
)
def test_accepts_supported_versions(version: str) -> None:
    database._check_version(version)


@pytest.mark.parametrize("version", ["2.6.1", "v2.5.14"])
def test_rejects_old_versions(version: str) -> None:
    with pytest.raises(RuntimeError, match=r"2\.6\.2 or later"):
        database._check_version(version)


def test_blank_token_is_unset() -> None:
    assert Settings(_env_file=None, MILVUS_TOKEN=" ").milvus_token is None


@pytest.fixture
def milvus(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    monkeypatch.setattr(settings, "vector_store", "milvus")
    monkeypatch.setattr(settings, "milvus_uri", "http://localhost:19530")
    monkeypatch.setattr(settings, "milvus_token", None)
    return monkeypatch


def test_rejects_milvus_lite_files(milvus: pytest.MonkeyPatch) -> None:
    milvus.setattr(settings, "milvus_uri", "./semcode.db")

    with pytest.raises(RuntimeError, match="Milvus Lite"):
        build_stores(dimensions=8)


@pytest.mark.parametrize(
    ("uri", "token", "warns"),
    [
        ("http://milvus.example.com:19530", "root:hunter2", True),
        ("https://x.zillizcloud.com", "hunter2", False),
        ("http://milvus:19530", "root:hunter2", False),
        ("http://milvus.example.com:19530", None, False),
    ],
)
def test_warns_when_token_goes_over_cleartext(
    milvus: pytest.MonkeyPatch, caplog, uri: str, token: str | None, warns: bool
) -> None:
    milvus.setattr(settings, "milvus_uri", uri)
    milvus.setattr(settings, "milvus_token", SecretStr(token) if token else None)

    with caplog.at_level(logging.WARNING):
        build_stores(dimensions=8)

    assert ("cleartext" in caplog.text) is warns
    assert "hunter2" not in caplog.text


async def test_close_before_first_use(milvus: pytest.MonkeyPatch) -> None:
    await build_stores(dimensions=8).close()


@pytest.fixture
def db(milvus: pytest.MonkeyPatch) -> Database:
    milvus.setattr(database, "FLUSH_AFTER", 0.05)
    db = Database()
    db._client = AsyncMock()
    return db


async def test_flushes_once_after_writes_pause(db: Database) -> None:
    for i in range(4):
        await db.upsert("symbols", [_row(str(i))])
        await asyncio.sleep(0.02)
    db._client.flush.assert_not_awaited()

    await asyncio.sleep(0.1)

    db._client.flush.assert_awaited_once()
    assert db._client.flush.await_args.args == ("symbols",)


async def test_close_flushes_pending_writes(db: Database) -> None:
    client = db._client
    await db.upsert("symbols", [_row("a")])

    await db.close()

    client.flush.assert_awaited_once()
    client.close.assert_awaited_once()


async def test_failed_flush_is_only_logged(db: Database, caplog) -> None:
    db._client.flush.side_effect = RuntimeError("rate limited")
    await db.upsert("symbols", [_row("a")])

    await db.close()

    assert "rate limited" in caplog.text


async def test_large_payload_is_valid_json(db: Database) -> None:
    pieces = to_payload({"source": '"\\' * 100_000})

    assert json.loads("".join(pieces))["source"] == '"\\' * 100_000
