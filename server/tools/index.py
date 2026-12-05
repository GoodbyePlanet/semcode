from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from server.indexer.pipeline import IndexPipeline
from server.state import get_store
from server.telemetry import OUTCOME_NOT_FOUND, record_outcome
from server.tools._services import unknown_service_message


def register_index_tools(mcp: MCPServer) -> None:

    @mcp.tool()
    async def reindex(
        service: str | None = None,
        force: bool = False,
    ) -> str:
        """Trigger reindexing of one or all services.

        Args:
            service: Name of the service to reindex. If omitted, all configured services are reindexed.
            force: If true, re-embed all files even if unchanged. Defaults to false (incremental).
        """
        store = get_store()
        pipeline = IndexPipeline(store)

        if service:
            result = await pipeline.index_service(service, force=force)
            if "error" in result:
                record_outcome(OUTCOME_NOT_FOUND)
                return await unknown_service_message(service)
            summary = (
                f"Reindex complete for `{service}`:\n"
                f"- Files indexed: {result['files']}\n"
                f"- Chunks created: {result['chunks']}\n"
                f"- Files skipped (unchanged): {result.get('skipped', 0)}"
            )
            if result.get("failed"):
                summary += (
                    f"\n- Files failed (fetch, parse or embedding error; "
                    f"previous index entries kept): {result['failed']}"
                )
            return summary
        else:
            results = await pipeline.index_all(force=force)
            lines = ["Reindex complete for all services:\n"]
            total_files = total_chunks = 0
            for svc_name, r in results.items():
                failed = f", {r['failed']} failed" if r.get("failed") else ""
                lines.append(
                    f"- **{svc_name}**: {r.get('files', 0)} files, "
                    f"{r.get('chunks', 0)} chunks "
                    f"({r.get('skipped', 0)} skipped{failed})"
                )
                total_files += r.get("files", 0)
                total_chunks += r.get("chunks", 0)
            lines.append(f"\n**Total**: {total_files} files, {total_chunks} chunks")
            return "\n".join(lines)
