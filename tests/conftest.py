"""Shared test setup. pytest loads this file automatically.

Fixtures here are handed to any test that names them as a parameter (like constructor
injection in C#): `bridge`, `client`, `mcp_client`, `call_tool`, `agent_server`,
`agent_server_with`.
"""

from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from helpers import AgentServerWith, ToolCaller, point_server_at
from mcp import Client
from mcp.types import CallToolResult
from mock_bridge import JsonDict, MockBridge, ReplyFunction, standard_reply

from gimp_mcp.bridge_client import BridgeClient
from gimp_mcp.config import ACTIVITY_LOG_SETTING, DEFAULT_TIMEOUT
from gimp_mcp.server import server

if TYPE_CHECKING:  # for type hints only: the server tests must run without PydanticAI
    from pydantic_ai.mcp import MCPToolset


@pytest.fixture
def anyio_backend() -> str:
    """Run async tests on asyncio, the same event loop the real server uses.

    anyio's pytest plugin (installed with mcp) reads this fixture. Test files opt in
    with `pytestmark = pytest.mark.anyio`.
    """
    return "asyncio"


@pytest.fixture(autouse=True)  # autouse: applies to every test without being asked for
def activity_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Send the server's activity log to a temp file, never the user's real log folder."""
    path = tmp_path / "activity.jsonl"
    monkeypatch.setenv(ACTIVITY_LOG_SETTING, str(path))
    return path


@pytest.fixture
async def bridge() -> AsyncIterator[MockBridge]:
    """A running mock bridge with standard replies, stopped after the test."""
    async with MockBridge() as mock:
        yield mock


@pytest.fixture
def client(bridge: MockBridge) -> BridgeClient:
    """A bridge client pointed at the mock bridge."""
    return BridgeClient(port=bridge.port, timeout=DEFAULT_TIMEOUT)


@pytest.fixture
async def mcp_client(bridge: MockBridge, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Client]:
    """An in-memory MCP client whose server talks to the standard mock bridge."""
    point_server_at(monkeypatch, bridge.port)  # read by the server's lifespan
    async with Client(server, raise_exceptions=True) as connected:
        yield connected


@pytest.fixture
def call_tool(monkeypatch: pytest.MonkeyPatch) -> ToolCaller:
    """A function that calls one tool against a mock bridge with its own replies.

        result, requests = await call_tool("get_preview", {}, reply=my_reply)

    Each call starts a fresh mock bridge (standard replies unless `reply` is given) and
    a fresh server, and stops both afterwards. A fixture that returns a function (a
    "factory fixture"), because it needs monkeypatch to point the server at the bridge.
    """

    async def call(
        tool: str, arguments: JsonDict, reply: ReplyFunction = standard_reply
    ) -> tuple[CallToolResult, list[JsonDict]]:
        async with MockBridge(reply) as plugin:
            point_server_at(monkeypatch, plugin.port)
            async with Client(server, raise_exceptions=True) as connected:
                result = await connected.call_tool(tool, arguments)
            return result, plugin.requests

    return call


@pytest.fixture
async def agent_server(
    bridge: MockBridge, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator["MCPToolset"]:
    """Our real server as gimp-agent starts it (a child process), on the standard mock bridge."""
    from gimp_agent.gimp_client import gimp_server  # here, not at the top: needs PydanticAI

    point_server_at(monkeypatch, bridge.port)  # the child gets a copy of the environment
    async with gimp_server() as toolset:
        yield toolset


@pytest.fixture
def agent_server_with(monkeypatch: pytest.MonkeyPatch) -> AgentServerWith:
    """Like agent_server, but on a mock bridge with the test's own replies.

        async with agent_server_with(replying_to("export_preview", no_image)) as server:

    A factory fixture like call_tool: each `async with` starts a mock bridge and the
    server, and stops both at the end of the block.
    """

    @asynccontextmanager  # turns this generator into an `async with` block (setup, yield, cleanup)
    async def serve(reply: ReplyFunction) -> AsyncGenerator["MCPToolset"]:
        from gimp_agent.gimp_client import gimp_server  # here, not at the top: needs PydanticAI

        async with MockBridge(reply) as plugin:
            point_server_at(monkeypatch, plugin.port)
            async with gimp_server() as toolset:
                yield toolset

    return serve
