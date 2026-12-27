from __future__ import annotations

from qdrant_client.models import Record, ScoredPoint

from server.store.base import SearchHit


def to_hit(point: ScoredPoint | Record) -> SearchHit:
    return SearchHit(
        id=str(point.id),
        payload=point.payload or {},
        # Scrolled records carry no score.
        score=point.score if isinstance(point, ScoredPoint) else 0.0,
    )
