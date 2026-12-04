from __future__ import annotations

import asyncio
import dataclasses
import json
import logging

from mcp.server.mcpserver import MCPServer
from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse

from server.config import ServiceConfig
from server.indexer.git_history import GitHistoryPipeline
from server.indexer.pipeline import IndexPipeline, ProgressEvent
from server.state import get_commit_store, get_service_registry, get_store

logger = logging.getLogger(__name__)


def register_http_routes(mcp: MCPServer) -> None:

    @mcp.custom_route("/reindex", methods=["POST"])
    async def reindex(request: Request) -> StreamingResponse:
        """POST /reindex — reindex code symbols, returns NDJSON stream.

        Emits progress frames while indexing, followed by a final summary frame:
            {"type": "progress", "phase": "discovery"|"upserting"|"cleanup",
             "current": int, "total": int, "percentage": float, "service": str}
        `current` counts files resolved (indexed, skipped, or failed) and only ever
        increases; indexing is concurrent, so frames arrive per batch, not per file.
            {"type": "done", "result": {"files": int, "chunks": int, "skipped": int,
                                        "failed": int}}

        Body (optional JSON):
            service: str      — service name; omit to reindex all
            force: bool       — re-embed unchanged files (default false)
            repo: str         — "owner/repo"; if present, registers `service` as this repo
                                 (no config.yaml entry needed) before indexing it. Requires `service`.
                                 `github_repo` is accepted as an alias.
            ref: str          — branch, tag, or commit SHA (default "main"); only used with repo.
                                 `github_ref` is accepted as an alias.
            source: str       — code source, "github" (default); only used with repo
            root: str         — optional subdirectory to scope indexing to; only used with repo
            exclude: list[str] — optional glob patterns to skip; only used with repo

        A service name already defined in config.yaml always wins over a same-named
        registration made this way.
        """
        body: dict = {}
        if request.headers.get("content-type", "").startswith("application/json"):
            raw = await request.body()
            if raw:
                body = json.loads(raw)

        service: str | None = body.get("service")
        force: bool = bool(body.get("force", False))
        repo: str | None = body.get("repo") or body.get("github_repo")

        if repo:
            if not service:
                return JSONResponse(
                    {"error": "'service' is required when 'repo' is provided"},
                    status_code=400,
                )
            ref = body.get("ref") or body.get("github_ref") or "main"
            try:
                svc = ServiceConfig(
                    name=service,
                    source=body.get("source", "github"),
                    repo=repo,
                    ref=ref,
                    root=body.get("root"),
                    exclude=body.get("exclude", []),
                )
            except ValidationError as exc:
                return JSONResponse(
                    {"error": f"invalid service definition: {exc.errors()[0]['msg']}"},
                    status_code=400,
                )
            await get_service_registry().upsert(svc)
            logger.info(
                "Registered ad-hoc service %s -> %s:%s@%s",
                service,
                svc.source,
                svc.repo,
                svc.ref,
            )

        pipeline = IndexPipeline(get_store())
        logger.info(
            "Reindex/stream started: service=%s force=%s", service or "ALL", force
        )

        async def generate():
            queue: asyncio.Queue = asyncio.Queue()

            async def callback(event: ProgressEvent) -> None:
                await queue.put(event)

            async def run() -> None:
                try:
                    if service:
                        result = await pipeline.index_service(
                            service, force=force, progress_callback=callback
                        )
                    else:
                        result = await pipeline.index_all(
                            force=force, progress_callback=callback
                        )
                    await queue.put({"__done__": True, "result": result})
                except Exception as exc:  # noqa: BLE001 — forward any failure to the client as an error frame
                    await queue.put(exc)

            task = asyncio.create_task(run())
            try:
                while True:
                    item = await queue.get()
                    if isinstance(item, Exception):
                        yield json.dumps({"type": "error", "message": str(item)}) + "\n"
                        break
                    if isinstance(item, dict):
                        yield (
                            json.dumps({"type": "done", "result": item["result"]})
                            + "\n"
                        )
                        break
                    yield (
                        json.dumps({"type": "progress", **dataclasses.asdict(item)})
                        + "\n"
                    )
            finally:
                await task

        return StreamingResponse(generate(), media_type="application/x-ndjson")

    @mcp.custom_route("/reindex-history", methods=["POST"])
    async def reindex_history(request: Request) -> StreamingResponse:
        """POST /reindex-history — index git commit history, returns NDJSON stream.

        Emits progress frames while indexing, followed by a final summary frame:
            {"type": "progress", "phase": "discovery"|"embedding"|"upserting",
             "current": int, "total": int, "percentage": float, "service": str}
            {"type": "done", "result": {"new": int, "skipped": int, "diff_updated": int}}

        Body (optional JSON):
            service: str  — service name; omit to index all
            force: bool   — re-index already indexed commits (default false)
        """
        body: dict = {}
        if request.headers.get("content-type", "").startswith("application/json"):
            raw = await request.body()
            if raw:
                body = json.loads(raw)

        service: str | None = body.get("service")
        force: bool = bool(body.get("force", False))

        pipeline = GitHistoryPipeline(get_commit_store())
        logger.info(
            "Reindex-history started: service=%s force=%s",
            service or "ALL",
            force,
        )

        async def generate():
            queue: asyncio.Queue = asyncio.Queue()

            async def callback(event: ProgressEvent) -> None:
                await queue.put(event)

            async def run() -> None:
                try:
                    if service:
                        result = await pipeline.index_service(
                            service, force=force, progress_callback=callback
                        )
                    else:
                        result = await pipeline.index_all(
                            force=force, progress_callback=callback
                        )
                    await queue.put({"__done__": True, "result": result})
                except Exception as exc:  # noqa: BLE001 — forward any failure to the client as an error frame
                    await queue.put(exc)

            task = asyncio.create_task(run())
            try:
                while True:
                    item = await queue.get()
                    if isinstance(item, Exception):
                        yield json.dumps({"type": "error", "message": str(item)}) + "\n"
                        break
                    if isinstance(item, dict):
                        yield (
                            json.dumps({"type": "done", "result": item["result"]})
                            + "\n"
                        )
                        break
                    yield (
                        json.dumps({"type": "progress", **dataclasses.asdict(item)})
                        + "\n"
                    )
            finally:
                await task

        return StreamingResponse(generate(), media_type="application/x-ndjson")
