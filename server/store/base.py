from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from server.config import ServiceConfig


@dataclass(frozen=True, slots=True)
class SparseVector:
    """BM25 term weights: `values[i]` belongs to the token hash `indices[i]`."""

    indices: list[int]
    values: list[float]


@dataclass(frozen=True, slots=True)
class SearchHit:
    id: str
    payload: dict[str, Any] = field(default_factory=dict)
    score: float = 0.0  # stays 0.0 for lookups that don't rank by similarity


class SymbolStore(Protocol):
    """Code symbols with a dense and a sparse vector each."""

    async def ensure_collection(self) -> None:
        """Create the storage if missing; raise if its vector size doesn't match."""
        ...

    async def upsert_chunks(
        self,
        chunks: list[dict[str, Any]],
        dense_vectors: list[list[float]],
        sparse_vectors: list[SparseVector],
    ) -> list[str]:
        """Store the chunks and return their ids, in input order."""
        ...

    async def get_point_ids_by_file(self, service: str, file_path: str) -> set[str]: ...

    async def delete_by_ids(self, point_ids: list[str]) -> None: ...

    async def delete_by_file(self, service: str, file_path: str) -> None: ...

    async def delete_by_service(self, service: str) -> None: ...

    async def get_indexed_file_hashes(self, service: str) -> dict[str, str]:
        """Return {file_path: file_hash} for all chunks of a service."""
        ...

    async def get_file_info(self, file_path: str) -> dict[str, Any] | None:
        """Return {service, file_hash} for an indexed file, or None."""
        ...

    async def search(
        self,
        dense_vector: list[float],
        sparse_vector: SparseVector,
        limit: int = 10,
        service: str | None = None,
        chunk_tier: str | None = None,
    ) -> list[SearchHit]:
        """Hybrid search: dense and sparse results fused with RRF (see `RRF_K`)."""
        ...

    async def find_by_name(
        self,
        name: str,
        symbol_type: str | None = None,
        service: str | None = None,
        chunk_tier: str | None = None,
        exact: bool = False,
    ) -> list[SearchHit]: ...

    async def get_service_stats(self) -> list[dict[str, Any]]: ...

    async def get_indexed_services(self) -> list[str]: ...

    async def collection_info(self) -> dict[str, Any]:
        """Return {collection, total_vectors, status, vector_size}."""
        ...


class CommitStore(Protocol):
    """Git commits with a dense vector each."""

    async def ensure_collection(self) -> None: ...

    async def get_indexed_shas(self, service: str) -> set[str]: ...

    async def upsert_commits(
        self,
        service: str,
        payloads: list[dict[str, Any]],
        vectors: list[list[float]],
    ) -> None: ...

    async def search(
        self,
        query_vector: list[float],
        service: str | None = None,
        limit: int = 10,
    ) -> list[SearchHit]: ...

    async def get_commit_by_sha(
        self, sha: str, service: str | None = None
    ) -> dict[str, Any] | None:
        """Return a commit's payload by its full or abbreviated SHA."""
        ...

    async def get_commits_without_diffs(self, service: str) -> list[str]: ...

    async def update_commit_diffs(
        self, service: str, payloads: list[dict[str, Any]]
    ) -> None:
        """Replace only the diff fields of commits that are already stored."""
        ...

    async def get_indexed_services(self) -> list[str]: ...

    async def delete_by_service(self, service: str) -> None: ...


class ServiceRegistry(Protocol):
    """Persists ad-hoc service definitions registered inline through `POST /reindex`
    (`github_repo` in the body), so a repo can be indexed without a `config.yaml` entry.

    Registered services behave like `config.yaml` ones: they're picked up by
    `load_effective_services`, so they show up in `list_indexed_services`/`index_stats`
    and survive `index_all`'s orphan cleanup.
    """

    async def upsert(self, svc: ServiceConfig) -> None: ...

    async def list_all(self) -> list[ServiceConfig]: ...


@dataclass(frozen=True, slots=True)
class Stores:
    """Everything one backend provides, over a single shared connection."""

    symbols: SymbolStore
    commits: CommitStore
    registry: ServiceRegistry
    close: Callable[[], Awaitable[None]]
