from __future__ import annotations

from server.config import settings
from server.store.base import Stores


def build_stores(dimensions: int) -> Stores:
    """Build the stores of the backend selected by `VECTOR_STORE`.

    Backends are imported lazily so only the selected one needs its driver installed.
    """
    backend = settings.vector_store
    try:
        match backend:
            case "qdrant":
                from server.store.qdrant import build
            case "pgvector":
                from server.store.pgvector import build
            case "milvus":
                from server.store.milvus import build
            case other:
                raise ValueError(f"Unknown VECTOR_STORE: {other!r}")
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            f"VECTOR_STORE={backend} needs the package {exc.name!r}. Install semcode "
            f"with its `{backend}` extra, e.g. `uv sync --extra {backend}`."
        ) from exc
    return build(dimensions)
