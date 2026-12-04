from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import patch

import pytest
from mcp.server.mcpserver import MCPServer

from server.telemetry import _call_state
from server.tools.search import file_content_cache


@pytest.fixture(autouse=True)
def clear_file_content_cache():
    """The get_code_context content cache is process-wide — keep tests isolated."""
    file_content_cache.clear()
    yield
    file_content_cache.clear()


def get_tool(register: Callable[[MCPServer], None], name: str) -> Callable:
    """Register a tool module against a throwaway MCPServer instance and return
    the underlying async function, bypassing MCP's request/response plumbing."""
    mcp = MCPServer("test")
    register(mcp)
    return mcp._tool_manager._tools[name].fn


@dataclass
class StubHit:
    payload: dict[str, Any] = field(default_factory=dict)
    score: float = 1.0


@pytest.fixture
def call_state() -> Iterator[dict[str, Any]]:
    """Run the tool as if inside an MCP tool call, so record_outcome/record_results
    land in the returned dict (the metrics middleware does this in production)."""
    state: dict[str, Any] = {}
    token = _call_state.set(state)
    yield state
    _call_state.reset(token)


@pytest.fixture
def cache_lookups() -> Iterator[list[str]]:
    """Collect the get_code_context cache results recorded during the test."""
    lookups: list[str] = []
    with patch("server.tools.search.record_cache", side_effect=lookups.append):
        yield lookups
