import pytest
from helpers import ToolCaller
from mcp import Client
from mock_bridge import IMAGE_STATE_RESULT, JsonDict, MockBridge, error_reply

pytestmark = pytest.mark.anyio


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


async def test_gimp_error_is_passed_on(call_tool: ToolCaller):
    error = {"type": "NoImage", "message": "no image is open in GIMP", "hint": "Create one."}

    async def no_image(request: JsonDict) -> bytes:
        return error_reply(request, error)

    result, _ = await call_tool("get_image_state", {}, reply=no_image)

    assert result.structured_content == {"ok": False, "error": error}
