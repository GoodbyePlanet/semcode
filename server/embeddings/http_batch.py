from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Sequence
from typing import Any

import httpx

from server.telemetry import (
    RETRY_5XX,
    RETRY_RATE_LIMIT,
    RETRY_TRANSPORT,
    embedding_operation,
    record_retry,
)

logger = logging.getLogger(__name__)

# Shared backoff schedule for all HTTP embedding providers.
BACKOFF_DELAYS: Sequence[float] = (10, 20, 30, 40)
ATTEMPTS = 4

# Transient network failures worth another attempt. httpx.TimeoutException is a
# subclass of TransportError, but naming it keeps the intent obvious.
_RETRYABLE_EXCEPTIONS = (httpx.TransportError, httpx.TimeoutException)


# Reads the provider's token count for one request from its response and parsed body.
UsageExtractor = Callable[[httpx.Response, Any], int | None]


def _delay(delays: Sequence[float], attempt: int) -> float:
    return delays[min(attempt, len(delays) - 1)]


def usage_from_body(*path: str) -> UsageExtractor:
    """Read an integer token count at *path* in the JSON body (e.g. usage.total_tokens)."""

    def extract(_: httpx.Response, data: Any) -> int | None:
        value = data
        for key in path:
            if not isinstance(value, dict):
                return None
            value = value.get(key)
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    return extract


def usage_from_header(name: str) -> UsageExtractor:
    """Read an integer token count from response header *name* (local TEI)."""

    def extract(resp: httpx.Response, _: Any) -> int | None:
        try:
            return int(resp.headers[name])
        except (KeyError, ValueError):
            return None

    return extract


async def post_with_retry(
    client: httpx.AsyncClient,
    url: str,
    body: dict,
    *,
    provider: str,
    dependency: str | None = None,
    attempts: int = ATTEMPTS,
    delays: Sequence[float] = BACKOFF_DELAYS,
) -> httpx.Response:
    """POST `body` to `url`, retrying rate limits, 5xx and transport errors.

    429 honours a `Retry-After` header when the server sends one, otherwise it
    falls back to the fixed backoff schedule. The final response is passed
    through `raise_for_status()`, so callers only ever see a 2xx. Each retry is
    counted under *dependency* (default: *provider*, lowercased).
    """
    dependency = dependency or provider.lower()
    resp: httpx.Response | None = None
    for attempt in range(attempts):
        retries_left = attempt < attempts - 1
        try:
            resp = await client.post(url, json=body)
        except _RETRYABLE_EXCEPTIONS as exc:
            if not retries_left:
                raise
            record_retry(dependency, RETRY_TRANSPORT)
            wait = _delay(delays, attempt)
            logger.warning(
                "%s request failed (%s: %s) — retrying in %.0fs (attempt %d/%d)",
                provider,
                type(exc).__name__,
                exc,
                wait,
                attempt + 1,
                attempts,
            )
            await asyncio.sleep(wait)
            continue

        if resp.status_code == 429:
            if retries_left:
                record_retry(dependency, RETRY_RATE_LIMIT)
            retry_after = float(resp.headers.get("Retry-After", 0))
            wait = retry_after if retry_after > 0 else _delay(delays, attempt)
            logger.warning(
                "%s rate-limited (429) — retrying in %.0fs (attempt %d/%d)",
                provider,
                wait,
                attempt + 1,
                attempts,
            )
            await asyncio.sleep(wait)
            continue

        if resp.status_code >= 500:
            if retries_left:
                record_retry(dependency, RETRY_5XX)
            wait = _delay(delays, attempt)
            logger.warning(
                "%s server error (%d) — retrying in %.0fs (attempt %d/%d)",
                provider,
                resp.status_code,
                wait,
                attempt + 1,
                attempts,
            )
            await asyncio.sleep(wait)
            continue

        break

    assert resp is not None  # a transport error on the last attempt re-raises
    if resp.status_code >= 400:
        logger.error("%s API error %d: %s", provider, resp.status_code, resp.text[:500])
    resp.raise_for_status()
    return resp


async def embed_in_batches(
    texts: list[str],
    *,
    client: httpx.AsyncClient,
    url: str,
    provider: str,
    batch_size: int,
    make_body: Callable[[list[str]], dict],
    extract: Callable[[Any], list[list[float]]],
    system: str | None = None,
    model: str | None = None,
    usage: UsageExtractor | None = None,
    attempts: int = ATTEMPTS,
    delays: Sequence[float] = BACKOFF_DELAYS,
) -> list[list[float]]:
    """Embed `texts` in chunks of `batch_size`, one retrying POST per chunk.

    `make_body` builds the provider-specific request payload for a chunk and
    `extract` pulls the vectors out of the decoded response.

    Each chunk is one ``embeddings`` telemetry operation: *system* is the
    ``EMBEDDINGS_PROVIDER`` value (default: *provider*, lowercased), *model* the
    configured model, and *usage* reads the provider's token count, if it reports one.
    """
    if not texts:
        return []
    system = system or provider.lower()
    all_vectors: list[list[float]] = []
    for i in range(0, len(texts), batch_size):
        batch = texts[i : i + batch_size]
        with embedding_operation(system, model) as call:
            resp = await post_with_retry(
                client,
                url,
                make_body(batch),
                provider=provider,
                dependency=system,
                attempts=attempts,
                delays=delays,
            )
            data = resp.json()
            if usage is not None:
                call.input_tokens = usage(resp, data)
            batch_vectors = extract(data)
            if len(batch_vectors) != len(batch):
                raise ValueError(
                    f"{provider} returned {len(batch_vectors)} vectors for "
                    f"{len(batch)} inputs — response may be malformed"
                )
        all_vectors.extend(batch_vectors)
    return all_vectors
