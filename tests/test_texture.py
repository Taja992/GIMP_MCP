"""Texture tools (gimp_mcp/tools/texture.py)."""

from typing import get_args

import pytest
from helpers import ToolCaller, bridge_constant, json_text_of
from mcp.types import ImageContent
from mock_bridge import CANNED_RESULTS, JsonDict, error_reply

from gimp_mcp.tools.texture import Generator, generate_texture

pytestmark = pytest.mark.anyio


async def test_make_seamless_sends_the_layer_and_shows_the_image(call_tool: ToolCaller):
    result, requests = await call_tool("make_seamless", {"layer_id": 9})

    assert requests[0]["cmd"] == "make_seamless"
    assert requests[0]["args"] == {"layer_id": 9}
    assert requests[1]["cmd"] == "export_preview"
    assert requests[1]["args"] == {"image_id": 1}  # the image the layer is in
    assert isinstance(result.content[0], ImageContent)
    assert json_text_of(result)["result"] == CANNED_RESULTS["make_seamless"]
    assert "tiles=2" in json_text_of(result)["next"]  # the texture check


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


async def test_generate_texture_sends_its_arguments_and_shows_the_image(call_tool: ToolCaller):
    args = {"kind": "cell-noise", "colors": ["#404040", "#9a9a9a"], "name": "stone"}
    result, requests = await call_tool("generate_texture", args)

    assert requests[0]["cmd"] == "generate_texture"
    assert requests[0]["args"] == {**args, "seamless": True}  # seamless by default
    assert requests[1]["cmd"] == "export_preview"
    assert isinstance(result.content[0], ImageContent)
    reply = json_text_of(result)
    assert reply["result"] == CANNED_RESULTS["generate_texture"]
    assert "tiles=2" in reply["next"]
    assert "power of two" not in reply["next"]  # 512 x 512


@pytest.mark.parametrize(
    "args",
    [
        {"kind": "clouds"},  # not a generator
        {"kind": "plasma", "colors": ["#ffffff"]},  # one color: nothing to map to
        {"kind": "plasma", "colors": ["white", "black"]},  # names, not hex
    ],
)
async def test_generate_texture_refuses_bad_arguments_before_gimp(call_tool: ToolCaller, args):
    result, requests = await call_tool("generate_texture", args)

    assert result.is_error
    assert requests == []


async def test_describe_filter_also_describes_generators(call_tool: ToolCaller):
    _, requests = await call_tool("describe_filter", {"filter": "maze"})

    assert requests[0]["args"] == {"filter": "maze"}


def test_server_and_bridge_offer_the_same_generators():
    # The model picks from Generator; the bridge runs GENERATORS: one list each side.
    assert get_args(Generator) == bridge_constant("GENERATORS")


def test_docstring_names_every_generator():
    assert generate_texture.__doc__ is not None
    for kind in get_args(Generator):
        assert kind in generate_texture.__doc__


async def test_generate_map_set_shows_the_normal_map_and_how_to_export(call_tool: ToolCaller):
    result, requests = await call_tool("generate_map_set", {"layer_id": 2, "strength": 6})

    assert requests[0]["cmd"] == "generate_map_set"
    assert requests[0]["args"] == {"layer_id": 2, "strength": 6}
    assert requests[1]["cmd"] == "export_preview"
    assert requests[1]["args"] == {"layer_id": 12}  # the normal map alone
    assert isinstance(result.content[0], ImageContent)
    reply = json_text_of(result)
    assert reply["result"] == CANNED_RESULTS["generate_map_set"]
    assert "layer 12" in reply["next"]
    assert "newest" not in reply["next"]  # the picture is of the image that changed
    assert "_normal" in reply["next"]
    assert "tiles=2" in reply["next"]


async def test_generate_map_set_refusal_comes_back_without_a_picture(call_tool: ToolCaller):
    error = {"type": "InvalidArgument", "message": "layer 2 is 100x100 at 5,5"}

    async def refuse(request: JsonDict) -> bytes:
        return error_reply(request, error)

    result, requests = await call_tool("generate_map_set", {"layer_id": 2}, reply=refuse)

    assert len(requests) == 1
    assert json_text_of(result) == {"ok": False, "error": error}


async def test_generate_map_set_refuses_a_strength_out_of_range(call_tool: ToolCaller):
    result, requests = await call_tool("generate_map_set", {"layer_id": 2, "strength": 0})

    assert result.is_error
    assert requests == []
