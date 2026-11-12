from collections.abc import AsyncIterator

import pytest
from mcp import Client
from mock_bridge import MockBridge, free_port

from gimp_mcp.server import server

pytestmark = pytest.mark.anyio  # run every async test in this file with anyio


@pytest.fixture
async def mcp_client(bridge: MockBridge, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Client]:
    """An in-memory MCP client whose server talks to the mock bridge."""
    monkeypatch.setenv("GIMP_MCP_PORT", str(bridge.port))  # read by the server's lifespan
    async with Client(server, raise_exceptions=True) as client:
        yield client


async def test_ping_gimp_is_listed_with_a_description(mcp_client: Client):
    tools = (await mcp_client.list_tools()).tools
    ping = next(tool for tool in tools if tool.name == "ping_gimp")

    assert ping.description is not None
    assert "Call this first" in ping.description
    assert ping.input_schema["properties"] == {}  # ctx is injected, not a model-facing argument


async def test_ping_gimp_returns_bridge_result(mcp_client: Client):
    result = await mcp_client.call_tool("ping_gimp", {})

    assert result.structured_content == {"ok": True, "result": {"pong": True}}


async def test_ping_gimp_without_bridge_returns_error_with_hint(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GIMP_MCP_PORT", str(free_port()))
    async with Client(server, raise_exceptions=True) as client:
        result = await client.call_tool("ping_gimp", {})

    assert result.structured_content is not None
    assert result.structured_content["ok"] is False
    error = result.structured_content["error"]
    assert error["type"] == "BridgeNotConnectedError"
    assert "Start Bridge" in error["hint"]
