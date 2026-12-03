"""Layer tools (gimp_mcp/tools/layers.py)."""

from typing import get_args

import pytest
from helpers import ToolCaller, bridge_constant, json_text_of
from mcp.types import ImageContent
from mock_bridge import CANNED_RESULTS, JsonDict, error_reply

from gimp_mcp.tools.layers import LayerMode

pytestmark = pytest.mark.anyio


async def test_transform_layer_sends_its_arguments_and_shows_the_image(call_tool: ToolCaller):
    rotate = {"layer_id": 9, "operation": "rotate", "angle": 15}
    result, requests = await call_tool("transform_layer", rotate)

    assert requests[0]["args"] == rotate
    assert requests[1] == {
        "id": requests[1]["id"],
        "cmd": "export_preview",
        "args": {"image_id": 1},  # the image the layer is in
    }
    assert isinstance(result.content[0], ImageContent)
    assert json_text_of(result)["result"] == CANNED_RESULTS["transform_layer"]


async def test_transform_errors_come_back_without_a_picture(call_tool: ToolCaller):
    error = {"type": "InvalidArgument", "message": "no layer with id 99"}

    async def refuse(request: JsonDict) -> bytes:
        return error_reply(request, error)

    result, requests = await call_tool(
        "transform_layer",
        {"layer_id": 99, "operation": "flip", "direction": "vertical"},
        reply=refuse,
    )

    assert [request["cmd"] for request in requests] == ["transform_layer"]
    assert json_text_of(result) == {"ok": False, "error": error}


@pytest.mark.parametrize(
    "args",
    [
        {"operation": "rotate", "angle": 90},  # no layer_id
        {"layer_id": 9, "operation": "shear"},
        {"layer_id": 9, "operation": "rotate", "angle": 400},
        {"layer_id": 9, "operation": "flip", "direction": "diagonal"},
        {"layer_id": 9, "operation": "scale", "width": 0, "height": 10},
    ],
)
async def test_bad_values_are_refused_before_gimp(call_tool: ToolCaller, args: JsonDict):
    result, requests = await call_tool("transform_layer", args)

    assert result.is_error
    assert requests == []


# --- add_layer, update_layer, delete_layer, duplicate_layer, merge_down ---


@pytest.mark.parametrize(
    ("tool", "args", "picture"),
    [
        ("add_layer", {"name": "glow"}, False),  # empty: nothing to see
        ("add_layer", {"name": "paper", "fill_color": "#ffffff"}, True),
        ("update_layer", {"layer_id": 9, "name": "title"}, False),  # a rename only
        ("update_layer", {"layer_id": 9, "opacity": 50, "position": 2}, True),
        ("update_layer", {"layer_id": 9, "fill_color": "#1e88e5"}, True),  # recolor a shape
        ("update_layer", {"layer_id": 9, "stroke_color": "#222", "stroke_width": 6}, True),
        ("delete_layer", {"layer_id": 9}, True),
        ("duplicate_layer", {"layer_id": 9}, False),  # looks the same until changed
        ("merge_down", {"layer_id": 9}, True),  # modes/opacities get baked in
    ],
)
async def test_layer_tools_send_a_picture_only_when_the_look_changes(
    call_tool: ToolCaller, tool: str, args: JsonDict, picture: bool
):
    result, requests = await call_tool(tool, args)

    assert requests[0]["cmd"] == tool
    assert requests[0]["args"] == args  # only what was given
    if picture:
        assert requests[1]["cmd"] == "export_preview"
        assert isinstance(result.content[0], ImageContent)
        assert json_text_of(result)["result"] == CANNED_RESULTS[tool]
    else:
        assert len(requests) == 1
        assert not any(isinstance(block, ImageContent) for block in result.content)
        assert json_text_of(result) == {"ok": True, "result": CANNED_RESULTS[tool]}


async def test_delete_errors_come_back_without_a_picture(call_tool: ToolCaller):
    error = {"type": "InvalidArgument", "message": "layer 2 is the image's only layer"}

    async def refuse(request: JsonDict) -> bytes:
        return error_reply(request, error)

    result, requests = await call_tool("delete_layer", {"layer_id": 2}, reply=refuse)

    assert [request["cmd"] for request in requests] == ["delete_layer"]
    assert json_text_of(result) == {"ok": False, "error": error}


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("add_layer", {"fill_color": "white"}),
        ("add_layer", {"name": ""}),
        ("update_layer", {"layer_id": 9, "opacity": 101}),
        ("update_layer", {"layer_id": 9, "mode": "glow"}),
        ("update_layer", {"layer_id": 9, "position": -1}),
        ("update_layer", {"opacity": 50}),  # no layer_id
        ("update_layer", {"layer_id": 9, "fill_color": "blue"}),
        ("update_layer", {"layer_id": 9, "stroke_width": 0}),
        ("update_layer", {"layer_id": 9, "stroke_width": 501}),
        ("delete_layer", {}),
        ("duplicate_layer", {"layer_id": 9, "name": ""}),
        ("merge_down", {"layer_id": "top"}),
    ],
)
async def test_layer_tools_refuse_bad_values_before_gimp(
    call_tool: ToolCaller, tool: str, args: JsonDict
):
    result, requests = await call_tool(tool, args)

    assert result.is_error
    assert requests == []


def test_server_and_bridge_offer_the_same_blend_modes():
    # Two copies of one list (the bridge can't import the server); this keeps them equal.
    assert get_args(LayerMode) == bridge_constant("LAYER_MODES")
