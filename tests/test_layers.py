"""Layer tools (gimp_mcp/tools/layers.py): transform_layer."""

import pytest
from helpers import ToolCaller, json_text_of
from mcp.types import ImageContent
from mock_bridge import CANNED_RESULTS, JsonDict, error_reply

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
