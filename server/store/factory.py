from __future__ import annotations

from server.config import settings
from server.store.base import Stores


def build_stores(dimensions: int) -> Stores:
    """Build the stores of the backend selected by `VECTOR_STORE`.

    Backends are imported lazily so only the selected one needs its driver installed.
    """
    match settings.vector_store:
        case "qdrant":
            from server.store.qdrant import build

            return build(dimensions)
        case other:
            raise ValueError(f"Unknown VECTOR_STORE: {other!r}")
