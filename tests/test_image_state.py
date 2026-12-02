import json

import pytest
from mcp import Client
from mock_bridge import IMAGE_STATE_RESULT, JsonDict, MockBridge

from gimp_mcp.server import server

pytestmark = pytest.mark.anyio


@pytest.fixture
async def mcp_client(bridge: MockBridge, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GIMP_MCP_PORT", str(bridge.port))
    async with Client(server, raise_exceptions=True) as client:
        yield client


async def test_returns_the_bridge_description(mcp_client: Client):
    result = await mcp_client.call_tool("get_image_state", {})

    assert result.structured_content == {"ok": True, "result": IMAGE_STATE_RESULT}


async def test_group_layers_are_nested(mcp_client: Client):
    result = await mcp_client.call_tool("get_image_state", {})

    assert result.structured_content is not None
    [group, background] = result.structured_content["result"]["layers"]
    assert [child["name"] for child in group["children"]] == ["Circle"]
    assert "children" not in background


async def test_image_id_is_sent_only_when_given(bridge: MockBridge, mcp_client: Client):
    await mcp_client.call_tool("get_image_state", {})
    await mcp_client.call_tool("get_image_state", {"image_id": 3})

    assert bridge.requests[0]["cmd"] == "get_image_state"
    assert bridge.requests[0]["args"] == {}  # bridge picks the newest image
    assert bridge.requests[1]["args"] == {"image_id": 3}


async def test_gimp_error_is_passed_on(monkeypatch: pytest.MonkeyPatch):
    error = {"type": "NoImage", "message": "no image is open in GIMP", "hint": "Create one."}

    async def reply(request: JsonDict) -> bytes | None:
        return json.dumps({"id": request["id"], "ok": False, "error": error}).encode()

    plugin = MockBridge(reply)
    await plugin.start()
    try:
        monkeypatch.setenv("GIMP_MCP_PORT", str(plugin.port))
        async with Client(server, raise_exceptions=True) as client:
            result = await client.call_tool("get_image_state", {})
    finally:
        await plugin.stop()

    assert result.structured_content == {"ok": False, "error": error}
