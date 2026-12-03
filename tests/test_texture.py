"""Texture tools (gimp_mcp/tools/texture.py)."""

import pytest
from helpers import ToolCaller, json_text_of
from mcp.types import ImageContent
from mock_bridge import CANNED_RESULTS, JsonDict, error_reply

pytestmark = pytest.mark.anyio


async def test_make_seamless_sends_the_layer_and_shows_the_image(call_tool: ToolCaller):
    result, requests = await call_tool("make_seamless", {"layer_id": 9})

    assert requests[0]["cmd"] == "make_seamless"
    assert requests[0]["args"] == {"layer_id": 9}
    assert requests[1]["cmd"] == "export_preview"
    assert requests[1]["args"] == {"image_id": 1}  # the image the layer is in
    assert isinstance(result.content[0], ImageContent)
    assert json_text_of(result)["result"] == CANNED_RESULTS["make_seamless"]


async def test_make_seamless_refusal_comes_back_without_a_picture(call_tool: ToolCaller):
    error = {
        "type": "InvalidArgument",
        "message": "layer 9 is 100x100 at 5,5, but the canvas is 512x512",
        "hint": "Make the layer cover the canvas first.",
    }

    async def refuse(request: JsonDict) -> bytes:
        return error_reply(request, error)

    result, requests = await call_tool("make_seamless", {"layer_id": 9}, reply=refuse)

    assert len(requests) == 1  # no export after a refusal
    assert not any(isinstance(block, ImageContent) for block in result.content)
    assert json_text_of(result) == {"ok": False, "error": error}
