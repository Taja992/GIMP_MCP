"""Tools for whole images (gimp_mcp/tools/image.py): create_canvas."""

import pytest
from helpers import ToolCaller
from mcp import Client
from mock_bridge import JsonDict, MockBridge, create_canvas_result, error_reply

pytestmark = pytest.mark.anyio


async def test_create_canvas_returns_the_new_ids(bridge: MockBridge, mcp_client: Client):
    args = {"width": 640, "height": 480, "background": "#1e1e1e"}
    result = await mcp_client.call_tool("create_canvas", args)

    assert result.structured_content == {"ok": True, "result": create_canvas_result(args)}
    assert bridge.requests[0]["cmd"] == "create_canvas"
    assert bridge.requests[0]["args"] == args


async def test_create_canvas_is_white_unless_told(bridge: MockBridge, mcp_client: Client):
    await mcp_client.call_tool("create_canvas", {"width": 64, "height": 64})

    assert bridge.requests[0]["args"]["background"] == "#ffffff"


@pytest.mark.parametrize("background", ["#fff", "#A0B1C2", "#ff000080", "transparent"])
async def test_create_canvas_takes_every_allowed_color(mcp_client: Client, background: str):
    result = await mcp_client.call_tool(
        "create_canvas", {"width": 64, "height": 64, "background": background}
    )

    assert not result.is_error


@pytest.mark.parametrize("background", ["white", "ff0000", "#12345", "#ff00001", "#gggggg"])
async def test_create_canvas_refuses_other_colors(call_tool: ToolCaller, background: str):
    # Same rule as the bridge: GEGL silently turns unknown color names into cyan.
    result, requests = await call_tool(
        "create_canvas", {"width": 64, "height": 64, "background": background}
    )

    assert result.is_error  # rejected by the SDK's argument check before our code runs
    assert requests == []  # nothing reached GIMP


@pytest.mark.parametrize("size", [{"width": 0}, {"height": 8193}, {"width": -5}])
async def test_create_canvas_refuses_sizes_out_of_range(call_tool: ToolCaller, size: JsonDict):
    result, requests = await call_tool("create_canvas", {"width": 64, "height": 64, **size})

    assert result.is_error
    assert requests == []


async def test_create_canvas_needs_a_size(mcp_client: Client):
    result = await mcp_client.call_tool("create_canvas", {"width": 64})

    assert result.is_error  # height is required


async def test_create_canvas_passes_on_gimp_errors(call_tool: ToolCaller):
    error = {"type": "InvalidArgument", "message": "'width' must be...", "hint": "e.g. 512"}

    async def refuse(request: JsonDict) -> bytes:
        return error_reply(request, error)

    result, _ = await call_tool("create_canvas", {"width": 64, "height": 64}, reply=refuse)

    assert result.structured_content == {"ok": False, "error": error}
