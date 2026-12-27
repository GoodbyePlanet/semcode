from __future__ import annotations

import warnings

from qdrant_client import AsyncQdrantClient

from server.config import Settings, settings

# qdrant-client warns on every client built with an API key over plain http, including
# loopback. That warning is silenced here; `build` in this package logs a more specific
# one instead, only for non-local hosts.
_INSECURE_KEY_WARNING = "Api key is used with an insecure connection"


def make_qdrant_client(cfg: Settings = settings) -> AsyncQdrantClient:
    """Build the Qdrant client that all stores share."""
    kwargs: dict[str, str] = {"url": cfg.qdrant_url}
    if cfg.qdrant_api_key is not None:
        kwargs["api_key"] = cfg.qdrant_api_key.get_secret_value()
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore", message=_INSECURE_KEY_WARNING, category=UserWarning
        )
        return AsyncQdrantClient(**kwargs)
