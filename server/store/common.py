"""Helpers every vector store backend shares, so ids and rankings can't drift."""

from __future__ import annotations

import ipaddress
import re
import uuid
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from server.config import ServiceConfig
from server.store.base import SearchHit

# Payload field holding the tokenized form of symbol_name (original identifier plus
# its camelCase/snake_case subwords). Backends index it for token-prefix matching, so
# partial-name lookups don't need a client-side scan.
SYMBOL_TOKENS_FIELD = "symbol_name_tokens"

FUZZY_MATCH_LIMIT = 50

# Shorter name tokens are ignored and longer ones cut, in the index and in queries.
MIN_TOKEN_LEN = 2
MAX_TOKEN_LEN = 30

# Reciprocal Rank Fusion constant for hybrid search, in Qdrant's convention: a result at
# 0-based position p in one list contributes 1 / (RRF_K + p). Backends that count ranks
# from 1 must use RRF_K - 1 to rank the same way.
RRF_K = 2

# Concurrent write round-trips one indexing run may have in flight against the store.
# Shared by the code pipeline, the git history pipeline and the commit stores.
WRITE_CONCURRENCY = 4


def _uuid5(key: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, key))


def symbol_point_id(
    service: str, file_path: str, symbol_name: str, start_line: int
) -> str:
    return _uuid5(f"{service}:{file_path}:{symbol_name}:{start_line}")


def commit_point_id(service: str, sha: str) -> str:
    return _uuid5(f"{service}:{sha}")


def service_point_id(name: str) -> str:
    return _uuid5(f"service_registry:{name}")


def name_tokens(text: str) -> list[str]:
    """Split text the way the Qdrant backend's PREFIX text index does.

    Tokens are purely alphanumeric, so they are safe inside any query syntax.
    """
    words = re.findall(r"[^\W_]+", text.lower())
    return list(
        dict.fromkeys(w[:MAX_TOKEN_LEN] for w in words if len(w) >= MIN_TOKEN_LEN)
    )


def service_to_payload(svc: ServiceConfig) -> dict[str, Any]:
    return {
        "name": svc.name,
        "source": svc.source,
        "repo": svc.repo,
        "ref": svc.ref,
        "root": svc.root,
        "exclude": svc.exclude,
        "registered_at": datetime.now(UTC).isoformat(),
    }


def payload_to_service(payload: dict[str, Any]) -> ServiceConfig:
    return ServiceConfig(
        name=payload["name"],
        source=payload.get("source", "github"),
        # Entries stored before `source` existed only carry the github_* keys.
        repo=payload.get("repo") or payload["github_repo"],
        ref=payload.get("ref") or payload.get("github_ref", "main"),
        root=payload.get("root"),
        exclude=payload.get("exclude") or [],
    )


def rank_by_name(hits: list[SearchHit], name: str) -> list[SearchHit]:
    """Exact name matches first, then prefix matches, then the rest.

    Stores return name lookups in arbitrary (e.g. id) order, which would otherwise bury
    an exact hit underneath incidental partial matches.
    """
    name_lower = name.lower()

    def rank(hit: SearchHit) -> int:
        symbol_name = (hit.payload.get("symbol_name") or "").lower()
        if symbol_name == name_lower:
            return 0
        return 1 if symbol_name.startswith(name_lower) else 2

    return sorted(hits, key=rank)


def is_cleartext_remote(url: str) -> bool:
    """True when `url` is plain http to a host that may be reached over a network.

    Loopback hosts and single-label hostnames (compose/k8s service names such as
    `qdrant`) are treated as local or private and don't count.
    """
    # qdrant-client accepts a scheme-less `localhost:6333`.
    if "//" not in url:
        url = f"//{url}"
    parts = urlsplit(url)
    if parts.scheme == "https":
        return False
    host = (parts.hostname or "").lower()
    if not host or host == "localhost":
        return False
    try:
        return not ipaddress.ip_address(host).is_loopback
    except ValueError:
        return "." in host
