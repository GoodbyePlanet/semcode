from __future__ import annotations

import logging

from mcp.server.mcpserver import MCPServer

from server.config import settings
from server.state import get_service_registry, get_store
from server.telemetry import OUTCOME_EMPTY, OUTCOME_UPSTREAM_ERROR, record_outcome

logger = logging.getLogger(__name__)


def register_stats_tools(mcp: MCPServer) -> None:

    @mcp.tool()
    async def list_indexed_services() -> str:
        """List all indexed services with file counts, chunk counts, languages, and last indexed time."""
        store = get_store()
        services = await store.get_service_stats()

        if not services:
            record_outcome(OUTCOME_EMPTY)
            return "No services indexed yet. Use `reindex` to index services."

        lines = [f"**{len(services)} service(s) indexed:**\n"]
        for svc in sorted(services, key=lambda s: s["service"]):
            lines.append(f"### {svc['service']}")
            lines.append(f"- Chunks: {svc['chunk_count']}")
            lines.append(f"- Files: {svc['file_count']}")
            lines.append(f"- Languages: {', '.join(svc['languages'])}")
            lines.append(f"- Last indexed: {svc.get('last_indexed', 'unknown')}")
            lines.append("")

        return "\n".join(lines)

    @mcp.tool()
    async def index_stats() -> str:
        """Show vector store statistics and configured services."""
        store = get_store()

        try:
            info = await store.collection_info()
        except Exception as exc:
            logger.exception("Failed to reach the vector store")
            record_outcome(OUTCOME_UPSTREAM_ERROR)
            return f"Could not reach the vector store: {exc}"

        configured = settings.load_services()
        registered = await get_service_registry().list_all()

        lines = [
            "## Code Search Index Stats\n",
            f"**Collection**: `{info['collection']}`",
            f"**Total vectors**: {info['total_vectors']}",
            f"**Vector dimensions**: {info['vector_size']}",
            f"**Status**: {info['status']}",
            "",
            f"**From config.yaml** ({len(configured)}):",
        ]
        for svc in configured:
            lines.append(f"- `{svc.name}` — `{svc.repo}@{svc.ref}`")

        lines.append("")
        lines.append(f"**Registered dynamically via API** ({len(registered)}):")
        for svc in registered:
            lines.append(f"- `{svc.name}` — `{svc.repo}@{svc.ref}`")

        lines.append("")
        lines.append(f"**Embeddings provider**: {settings.embeddings_provider}")
        provider_endpoint = {
            "jina": settings.jina_url,
            "ollama": settings.ollama_url,
            "voyage": settings.voyage_url,
            "openai": settings.openai_url,
        }.get(settings.embeddings_provider)
        if provider_endpoint:
            lines.append(f"**Embeddings endpoint**: {provider_endpoint}")

        return "\n".join(lines)
