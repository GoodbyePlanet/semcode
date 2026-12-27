from __future__ import annotations

import contextlib

import pytest

from server.store.base import Stores
from tests.store_contract.helpers import commit, dense

pytestmark = pytest.mark.integration


async def test_empty_store(stores: Stores) -> None:
    store = stores.commits

    await store.upsert_commits("billing", [], [])

    assert await store.search(dense()) == []
    assert await store.get_indexed_shas("billing") == set()
    assert await store.get_indexed_services() == []
    assert await store.get_commits_without_diffs("billing") == []
    assert await store.get_commit_by_sha("abc") is None


async def test_rejects_vector_count_mismatch(stores: Stores) -> None:
    with pytest.raises(ValueError, match="mismatch"):
        await stores.commits.upsert_commits("billing", [commit("a")], [])


async def test_search_ranks_by_cosine_and_filters_by_service(stores: Stores) -> None:
    store = stores.commits
    near, far = commit("near"), commit("far")
    await store.upsert_commits("billing", [far, near], [dense(5), dense(1)])
    other = commit("other", service="shipping")
    await store.upsert_commits("shipping", [other], [dense(0)])

    hits = await store.search(dense())
    assert [h.payload["sha"] for h in hits] == ["other", "near", "far"]
    # Cosine similarity of (1, 0) with (1, 0), (1, 0.1) and (1, 0.5).
    assert [h.score for h in hits] == pytest.approx([1.0, 0.99504, 0.89443], abs=1e-3)

    hits = await store.search(dense(), service="billing")
    assert [h.payload for h in hits] == [near, far]
    assert len(await store.search(dense(), limit=1)) == 1


async def test_get_commit_by_full_and_short_sha(stores: Stores) -> None:
    store = stores.commits
    full = "abcdef0123456789abcdef0123456789abcdef01"
    billing, shipping = commit(full), commit(full, service="shipping")
    decoy = commit("ffffff0123456789abcdef0123456789abcdef01")
    await store.upsert_commits("billing", [decoy, billing], [dense()] * 2)
    await store.upsert_commits("shipping", [shipping], [dense()])

    for sha in (full, full[:7]):
        assert await store.get_commit_by_sha(sha, service="billing") == billing
        assert await store.get_commit_by_sha(sha, service="shipping") == shipping
        assert (await store.get_commit_by_sha(sha))["sha"] == full
        assert await store.get_commit_by_sha(sha, service="unknown") is None


@pytest.mark.parametrize("sha", ["0123456", "%", "abc%", "______", "' OR 1=1 --"])
async def test_short_sha_matches_only_a_literal_prefix(
    stores: Stores, sha: str
) -> None:
    await stores.commits.upsert_commits("billing", [commit("abcdef0123456")], [dense()])

    assert await stores.commits.get_commit_by_sha(sha) is None


async def test_update_diffs_changes_only_the_diff_fields(stores: Stores) -> None:
    store = stores.commits
    before = commit("a")
    await store.upsert_commits("billing", [before, commit("b")], [dense(1), dense(2)])
    diff = {
        "files": [{"filename": "x.py", "status": "modified", "patch": "+žluť"}],
        "has_diff": True,
        "diff_truncated": True,
    }

    await store.update_commit_diffs("billing", [{"sha": "a", **diff}])

    assert await store.get_commit_by_sha("a") == before | diff
    assert await store.get_commits_without_diffs("billing") == ["b"]
    hits = await store.search(dense())  # the vector must survive the update
    assert [h.payload["sha"] for h in hits] == ["a", "b"]


async def test_update_diffs_never_creates_a_commit(stores: Stores) -> None:
    """Backends may raise or ignore an unknown SHA; Qdrant raises."""
    await stores.commits.upsert_commits("billing", [commit("a")], [dense()])

    with contextlib.suppress(Exception):
        await stores.commits.update_commit_diffs(
            "billing", [commit("new", has_diff=True)]
        )

    assert await stores.commits.get_indexed_shas("billing") == {"a"}


async def test_commits_without_diffs_include_those_missing_the_field(
    stores: Stores,
) -> None:
    old = commit("old")
    del old["has_diff"]
    commits = [old, commit("pending"), commit("done", has_diff=True)]
    await stores.commits.upsert_commits("billing", commits, [dense()] * 3)

    missing = await stores.commits.get_commits_without_diffs("billing")

    assert sorted(missing) == ["old", "pending"]


async def test_large_diff_is_stored(stores: Stores) -> None:
    """The pipeline's largest commits: 50 files with 2,000 characters of patch each.

    Backends with a size limit may cut patches, but must keep the commit readable.
    """
    files = [{"filename": f"{i}.py", "patch": "+" * 2000} for i in range(50)]
    await stores.commits.upsert_commits("billing", [commit("a")], [dense()])

    await stores.commits.update_commit_diffs(
        "billing", [{"sha": "a", "files": files, "has_diff": True}]
    )

    stored = await stores.commits.get_commit_by_sha("a")
    assert stored["has_diff"] is True
    assert stored["files"][0]["filename"] == "0.py"


async def test_many_commits_across_services(stores: Stores) -> None:
    store = stores.commits
    shas = [f"{i:040d}" for i in range(1100)]  # more than one page and one write batch
    await store.upsert_commits("billing", [commit(s) for s in shas], [dense()] * 1100)
    shared = commit(shas[0], service="shipping")
    await store.upsert_commits("shipping", [shared], [dense()])

    assert await store.get_indexed_shas("billing") == set(shas)
    assert len(await store.get_commits_without_diffs("billing")) == 1100
    assert await store.get_indexed_services() == ["billing", "shipping"]

    await store.delete_by_service("billing")

    assert await store.get_indexed_services() == ["shipping"]
    assert await store.get_indexed_shas("shipping") == {shas[0]}
