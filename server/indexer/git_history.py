from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

import httpx

from server.config import settings
from server.embeddings.base import EmbeddingProvider
from server.embeddings.factory import get_embedding_provider
from server.indexer.cleanup import prune_orphaned_services
from server.indexer.pipeline import ProgressEvent, drain_batches, embed_batch_size
from server.indexer.sources.base import CodeSource, SourceCommit
from server.indexer.sources.factory import get_source
from server.state import get_reindex_lock, get_service_registry
from server.store.commit_store import CommitStore
from server.store.service_registry import ServiceRegistry, load_effective_services
from server.telemetry import (
    COMMIT_DIFF_UPDATED,
    COMMIT_NEW,
    COMMIT_SKIPPED,
    INDEX_KIND_HISTORY,
    PURPOSE_HISTORY,
    IndexRun,
    index_run,
    with_embedding_purpose,
)

logger = logging.getLogger(__name__)

# Concurrent diff fetches, matching _DIFF_CONCURRENCY in the code sources.
_FETCH_CONCURRENCY = 10
# Embedding batches' worth of fetched commits allowed to wait for the embedder.
# Bounds peak memory and applies backpressure to the fetchers.
_QUEUED_BATCHES = 2


def _build_embedding_text(commit: SourceCommit, service_name: str) -> str:
    parts = [
        f"Commit to {service_name} by {commit.author_name}",
        f"Date: {commit.committed_at}",
        "",
        commit.message,
    ]
    if commit.files:
        file_list = ", ".join(f.filename for f in commit.files[:20])
        parts.append(f"\nFiles changed: {file_list}")
    return "\n".join(parts)


_MAX_FILES_IN_PAYLOAD = 50
_MAX_PATCH_CHARS = 2000


def _commit_to_payload(commit: SourceCommit, service_name: str) -> dict[str, Any]:
    files_payload = [
        {
            "filename": f.filename,
            "status": f.status,
            "additions": f.additions,
            "deletions": f.deletions,
            "patch": (f.patch or "")[:_MAX_PATCH_CHARS],
        }
        for f in commit.files[:_MAX_FILES_IN_PAYLOAD]
    ]
    return {
        "sha": commit.sha,
        "service": service_name,
        "message": commit.message,
        "author_name": commit.author_name,
        "author_email": commit.author_email,
        "committed_at": commit.committed_at,
        "indexed_at": datetime.now(UTC).isoformat(),
        "files": files_payload,
        "has_diff": len(files_payload) > 0,
        "diff_truncated": len(commit.files) > _MAX_FILES_IN_PAYLOAD,
    }


@dataclass(slots=True)
class _FetchedCommit:
    commit: SourceCommit
    text: str  # embedding text, built once and reused for batching and embedding


async def _produce_commits_with_diffs(
    source: CodeSource,
    commits: list[SourceCommit],
    service_name: str,
    http_client: httpx.AsyncClient,
    queue: asyncio.Queue[_FetchedCommit | None],
) -> None:
    """Fetches each commit's diff concurrently, feeding results to *queue*.

    Always ends with the ``None`` sentinel unless cancelled: the consumer only
    cancels after it has stopped reading, so a sentinel then could block forever.
    """
    sem = asyncio.Semaphore(_FETCH_CONCURRENCY)

    async def _fetch_one(commit: SourceCommit) -> None:
        async with sem:
            try:
                [commit] = await source.fetch_commits_with_diffs(
                    [commit], client=http_client
                )
            except Exception as exc:  # noqa: BLE001 — index the commit without its diff, as the sources do
                logger.warning("Failed to fetch diff for %s: %s", commit.sha[:8], exc)
                commit = replace(commit, files=[])
        # Queued outside the semaphore so a full queue holds no fetch slot.
        await queue.put(
            _FetchedCommit(commit, _build_embedding_text(commit, service_name))
        )

    try:
        await asyncio.gather(*(_fetch_one(c) for c in commits))
    finally:
        task = asyncio.current_task()
        if task is None or not task.cancelling():
            await queue.put(None)


def _record_commits(
    run: IndexRun, *, new: int, skipped: int, diff_updated: int
) -> None:
    run.record_commits(COMMIT_NEW, new)
    run.record_commits(COMMIT_SKIPPED, skipped)
    run.record_commits(COMMIT_DIFF_UPDATED, diff_updated)


class GitHistoryPipeline:
    def __init__(
        self, store: CommitStore, registry: ServiceRegistry | None = None
    ) -> None:
        self._store = store
        self._embedder: EmbeddingProvider = get_embedding_provider()
        self._registry = registry or get_service_registry()

    async def _index_new_commits(
        self,
        source: CodeSource,
        commits: list[SourceCommit],
        service_name: str,
        http_client: httpx.AsyncClient,
        run: IndexRun,
        progress_callback: Callable[[ProgressEvent], Awaitable[None]] | None,
    ) -> tuple[int, Exception | None]:
        """Fetches, embeds and upserts *commits* as an overlapping pipeline.

        Diff fetching runs ahead in a producer task while earlier batches embed
        and write. Returns the commits written and the embedding error that
        stopped the run, if any. Batches written before a failure stay written;
        the next run skips them as already indexed.
        """
        batch_size = embed_batch_size(self._embedder)
        queue: asyncio.Queue[_FetchedCommit | None] = asyncio.Queue(
            maxsize=_QUEUED_BATCHES * batch_size
        )
        total = len(commits)

        async def _produce() -> None:
            # Overlaps the embed/upsert batches below: the trace shows the
            # pipelining as concurrent spans.
            with run.phase("fetch_diffs"):
                await _produce_commits_with_diffs(
                    source, commits, service_name, http_client, queue
                )

        async def _emit(phase: str, current: int) -> None:
            if progress_callback:
                await progress_callback(
                    ProgressEvent(
                        phase=phase,
                        current=current,
                        total=total,
                        percentage=round(current / max(total, 1) * 100, 1),
                        service=service_name,
                    )
                )

        written = 0
        error: Exception | None = None
        drained = False
        producer = asyncio.create_task(_produce())
        try:
            async for batch in drain_batches(
                queue, batch_size, size=lambda _: 1, chars=lambda f: len(f.text)
            ):
                try:
                    with run.phase("embed"):
                        vectors = await self._embedder.embed_batch(
                            [f.text for f in batch]
                        )
                except Exception as exc:  # noqa: BLE001 — surface any provider failure, don't crash the pipeline
                    error = exc
                    break
                await _emit("embedding", written + len(batch))

                payloads = [_commit_to_payload(f.commit, service_name) for f in batch]
                with run.phase("upsert"):
                    await self._store.upsert_commits(service_name, payloads, vectors)
                written += len(batch)
                await _emit("upserting", written)
            else:
                drained = True
        finally:
            if not drained:
                # Stopped early (embedding or write failure, or cancellation):
                # the producer may be blocked on a full queue nobody reads.
                producer.cancel()
            # After a clean drain this re-raises any producer failure; otherwise
            # it only reaps the cancellation caused above.
            await asyncio.gather(producer, return_exceptions=not drained)
        return written, error

    @with_embedding_purpose(PURPOSE_HISTORY)
    async def index_service(
        self,
        service_name: str,
        force: bool = False,
        progress_callback: Callable[[ProgressEvent], Awaitable[None]] | None = None,
    ) -> dict[str, int]:
        await self._store.ensure_collection()
        services = await load_effective_services(self._registry)
        svc = next((s for s in services if s.name == service_name), None)
        if svc is None:
            return {"error": 1, "new": 0, "skipped": 0}

        async with (
            get_reindex_lock(f"history:{svc.name}"),
            httpx.AsyncClient() as http_client,
        ):
            with index_run(INDEX_KIND_HISTORY, svc.name) as run:
                source = get_source(svc)
                with run.phase("discovery"):
                    commits = await source.list_commits(
                        svc.ref,
                        root=svc.root,
                        max_commits=settings.git_history_max_commits,
                        client=http_client,
                    )

                if progress_callback:
                    await progress_callback(
                        ProgressEvent(
                            phase="discovery",
                            current=len(commits),
                            total=len(commits),
                            percentage=100.0,
                            service=service_name,
                        )
                    )

                with run.phase("discovery.index_state"):
                    existing_shas = (
                        set() if force else await self._store.get_indexed_shas(svc.name)
                    )
                    shas_without_diffs = (
                        set(await self._store.get_commits_without_diffs(svc.name))
                        if not force
                        else set()
                    )
                new_commits = [c for c in commits if c.sha not in existing_shas]
                skipped = len(commits) - len(new_commits)
                commits_needing_diffs = [
                    c for c in commits if c.sha in shas_without_diffs
                ]

                if not new_commits and not commits_needing_diffs:
                    _record_commits(run, new=0, skipped=skipped, diff_updated=0)
                    return {"new": 0, "skipped": skipped, "diff_updated": 0}

                written = 0
                diff_updated = 0

                if new_commits:
                    logger.info(
                        "Indexing %d new commits in %s", len(new_commits), service_name
                    )
                    written, error = await self._index_new_commits(
                        source,
                        new_commits,
                        svc.name,
                        http_client,
                        run,
                        progress_callback,
                    )
                    if error is not None:
                        logger.error(
                            "Embedding failed for %s git history after %d of %d "
                            "commits: %s",
                            service_name,
                            written,
                            len(new_commits),
                            error,
                        )
                        run.fail(type(error).__qualname__)
                        return {
                            "error": 1,
                            "new": written,
                            "skipped": skipped,
                            "diff_updated": 0,
                        }
                    logger.info("Indexed %d new commits for %s", written, service_name)

                if commits_needing_diffs:
                    logger.info(
                        "Fetching diffs for %d existing commits in %s",
                        len(commits_needing_diffs),
                        service_name,
                    )
                    with run.phase("fetch_diffs"):
                        commits_needing_diffs = await source.fetch_commits_with_diffs(
                            commits_needing_diffs, client=http_client
                        )
                    payloads = [
                        _commit_to_payload(c, svc.name) for c in commits_needing_diffs
                    ]
                    with run.phase("upsert"):
                        await self._store.update_commit_diffs(svc.name, payloads)
                    diff_updated = len(commits_needing_diffs)

                    if progress_callback:
                        await progress_callback(
                            ProgressEvent(
                                phase="upserting",
                                current=diff_updated,
                                total=diff_updated,
                                percentage=100.0,
                                service=service_name,
                            )
                        )

                _record_commits(
                    run, new=written, skipped=skipped, diff_updated=diff_updated
                )
                return {
                    "new": written,
                    "skipped": skipped,
                    "diff_updated": diff_updated,
                }

    async def index_all(
        self,
        force: bool = False,
        progress_callback: Callable[[ProgressEvent], Awaitable[None]] | None = None,
    ) -> dict[str, Any]:
        services = await load_effective_services(self._registry)
        await self._store.ensure_collection()
        await prune_orphaned_services(
            self._store, {s.name for s in services}, label="git commits"
        )

        results: dict[str, Any] = {}
        for svc in services:
            logger.info("Indexing git history for: %s", svc.name)
            results[svc.name] = await self.index_service(
                svc.name, force=force, progress_callback=progress_callback
            )
        return results
