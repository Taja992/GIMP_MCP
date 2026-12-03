"""Brand palette tools (gimp_mcp/tools/palette.py)."""

import pytest
from helpers import ToolCaller, bridge_constant, json_text_of
from mcp.types import ImageContent
from mock_bridge import CANNED_RESULTS, JsonDict, error_reply

from gimp_mcp.tools.palette import DEFAULT_PICK_COUNT, MAX_PALETTE_COLORS, MAX_PICK_COUNT

pytestmark = pytest.mark.anyio


async def test_save_palette_sends_named_colors_without_a_count(call_tool: ToolCaller):
    colors = {"primary": "#ff6600", "ink": "#222222"}
    result, requests = await call_tool("save_palette", {"name": "Sunny", "colors": colors})

    # count only matters when picking, so it isn't sent with given colors
    assert requests[0]["args"] == {"name": "Sunny", "colors": colors, "overwrite": False}
    assert len(requests) == 1  # no picture: a palette doesn't change the image
    assert result.structured_content == {"ok": True, "result": CANNED_RESULTS["save_palette"]}


async def test_save_palette_picks_five_colors_unless_told(call_tool: ToolCaller):
    _, requests = await call_tool("save_palette", {"name": "From logo", "from_image_id": 1})

    assert requests[0]["args"] == {
        "name": "From logo",
        "from_image_id": 1,
        "overwrite": False,
        "count": DEFAULT_PICK_COUNT,
    }


async def test_get_palette_lists_names_or_reads_one(call_tool: ToolCaller):
    _, requests = await call_tool("get_palette", {})
    assert requests[0]["args"] == {}

    result, requests = await call_tool("get_palette", {"name": "Sunny"})
    assert requests[0]["args"] == {"name": "Sunny"}
    assert result.structured_content == {"ok": True, "result": CANNED_RESULTS["get_palette"]}


async def test_snap_to_palette_shows_the_image(call_tool: ToolCaller):
    args = {"layer_id": 9, "palette": "Sunny"}
    result, requests = await call_tool("snap_to_palette", args)

    assert requests[0]["args"] == args
    assert requests[1]["cmd"] == "export_preview"
    assert requests[1]["args"] == {"image_id": 1}  # the image the layer is in
    assert isinstance(result.content[0], ImageContent)
    assert json_text_of(result)["result"] == CANNED_RESULTS["snap_to_palette"]


async def test_snap_errors_come_back_without_a_picture(call_tool: ToolCaller):
    error = {"type": "NotFound", "message": "no palette named 'Sunyy'", "hint": "Sunny"}

    async def refuse(request: JsonDict) -> bytes:
        return error_reply(request, error)

    result, requests = await call_tool(
        "snap_to_palette", {"layer_id": 9, "palette": "Sunyy"}, reply=refuse
    )

    assert [request["cmd"] for request in requests] == ["snap_to_palette"]
    assert json_text_of(result) == {"ok": False, "error": error}


def test_server_and_bridge_have_the_same_palette_limits():
    # Two copies (the bridge can't import the server); this keeps them equal.
    assert bridge_constant("DEFAULT_PICK_COUNT") == DEFAULT_PICK_COUNT
    assert bridge_constant("MAX_PICK_COUNT") == MAX_PICK_COUNT
    assert bridge_constant("MAX_PALETTE_COLORS") == MAX_PALETTE_COLORS


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("save_palette", {"name": ""}),
        ("save_palette", {"name": "Sunny", "colors": {}}),
        ("save_palette", {"name": "Sunny", "colors": {"primary": "orange"}}),
        ("save_palette", {"name": "Sunny", "from_image_id": 1, "count": 0}),
        ("save_palette", {"name": "Sunny", "from_image_id": 1, "count": 33}),
        ("get_palette", {"name": ""}),
        ("snap_to_palette", {"layer_id": 9}),  # no palette
        ("snap_to_palette", {"layer_id": 9, "palette": ""}),
    ],
)
async def test_bad_values_are_refused_before_gimp(call_tool: ToolCaller, tool: str, args: JsonDict):
    result, requests = await call_tool(tool, args)

    assert result.is_error
    assert requests == []
