import json
from collections.abc import AsyncIterator

import pytest
from mcp import Client
from mcp.types import TextContent
from mock_bridge import PING_RESULT, JsonDict, MockBridge, free_port

from gimp_mcp.server import server

pytestmark = pytest.mark.anyio  # run every async test in this file with anyio


def json_text_of(result) -> JsonDict:
    """The JSON text block of a tool result (for tools that reply as text)."""
    [text] = [block for block in result.content if isinstance(block, TextContent)]
    return json.loads(text.text)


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

    assert result.structured_content == {"ok": True, "result": PING_RESULT}  # no warning/note


async def test_ping_gimp_without_bridge_returns_error_with_hint(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GIMP_MCP_PORT", str(free_port()))
    async with Client(server, raise_exceptions=True) as client:
        result = await client.call_tool("ping_gimp", {})

    assert result.structured_content is not None
    assert result.structured_content["ok"] is False
    error = result.structured_content["error"]
    assert error["type"] == "BridgeNotConnectedError"
    assert "Start Bridge" in error["hint"]


async def test_execute_python_forwards_code_and_returns_result(
    bridge: MockBridge, mcp_client: Client
):
    result = await mcp_client.call_tool("execute_python", {"code": "print('hi')\nresult = 42"})

    info = json_text_of(result)  # execute_python replies as text, since it can carry a picture
    assert info["ok"] is True
    assert info["result"] == {"output": "hi\n", "result": 42}
    assert bridge.requests[0]["cmd"] == "execute_python"  # then export_preview (test_auto_preview)
    assert bridge.requests[0]["args"] == {"code": "print('hi')\nresult = 42"}


async def test_execute_python_rejects_out_of_range_timeout(mcp_client: Client):
    result = await mcp_client.call_tool("execute_python", {"code": "x = 1", "timeout_seconds": 0})

    assert result.is_error  # rejected by the SDK's argument check before our code runs


@pytest.mark.parametrize("value", ["0", "false", "No", "off"])
async def test_execute_python_can_be_turned_off(
    bridge: MockBridge, monkeypatch: pytest.MonkeyPatch, value: str
):
    monkeypatch.setenv("GIMP_MCP_PORT", str(bridge.port))
    monkeypatch.setenv("GIMP_MCP_ALLOW_PYTHON", value)
    async with Client(server, raise_exceptions=True) as client:
        result = await client.call_tool("execute_python", {"code": "print('hi')"})

    info = json_text_of(result)
    assert info["ok"] is False
    assert info["error"]["type"] == "PythonDisabled"
    assert "GIMP_MCP_ALLOW_PYTHON" in info["error"]["hint"]
    assert bridge.requests == []  # nothing reached GIMP


async def ping_against_plugin(ping_result: JsonDict, monkeypatch: pytest.MonkeyPatch) -> JsonDict:
    """Call ping_gimp against a mock plug-in that answers ping with `ping_result`."""

    async def reply(request: JsonDict) -> bytes | None:
        return json.dumps({"id": request["id"], "ok": True, "result": ping_result}).encode()

    plugin = MockBridge(reply)
    await plugin.start()
    try:
        monkeypatch.setenv("GIMP_MCP_PORT", str(plugin.port))
        async with Client(server, raise_exceptions=True) as client:
            result = await client.call_tool("ping_gimp", {})
    finally:
        await plugin.stop()
    assert result.structured_content is not None
    return result.structured_content


async def test_ping_gimp_warns_when_plugin_protocol_is_older(monkeypatch: pytest.MonkeyPatch):
    reply = await ping_against_plugin({**PING_RESULT, "protocol_version": 0}, monkeypatch)

    assert reply["ok"] is True
    assert "GIMP plug-in is outdated" in reply["warning"]
    assert "note" not in reply


async def test_ping_gimp_warns_when_plugin_sends_no_protocol(monkeypatch: pytest.MonkeyPatch):
    reply = await ping_against_plugin({"pong": True}, monkeypatch)  # a plug-in from before this

    assert "GIMP plug-in is outdated" in reply["warning"]


async def test_ping_gimp_warns_when_server_protocol_is_older(monkeypatch: pytest.MonkeyPatch):
    reply = await ping_against_plugin({**PING_RESULT, "protocol_version": 999}, monkeypatch)

    assert "MCP server is outdated" in reply["warning"]


async def test_ping_gimp_notes_when_only_version_differs(monkeypatch: pytest.MonkeyPatch):
    reply = await ping_against_plugin({**PING_RESULT, "bridge_version": "0.0.9"}, monkeypatch)

    assert "0.0.9" in reply["note"]
    assert "warning" not in reply
