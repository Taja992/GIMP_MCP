"""Tools for whole images (gimp_mcp/tools/image.py)."""

import pytest
from helpers import ToolCaller, bridge_constant, json_text_of
from mcp import Client
from mcp.types import ImageContent
from mock_bridge import CANNED_RESULTS, JsonDict, MockBridge, create_canvas_result, error_reply

from gimp_mcp.tools.image import DEFAULT_VARIANT_SIZES, MAX_VARIANTS, export_image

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


# --- open_image, export_image, resize_canvas ---


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("open_image", {"path": "C:/pics/photo.png"}),
        ("resize_canvas", {"width": 612, "height": 612, "offset_x": 50, "offset_y": 50}),
    ],
)
async def test_tools_that_change_the_image_show_it(
    call_tool: ToolCaller, tool: str, args: JsonDict
):
    result, requests = await call_tool(tool, args)

    assert requests[0]["cmd"] == tool
    assert requests[0]["args"] == args
    assert requests[1]["cmd"] == "export_preview"
    assert requests[1]["args"] == {"image_id": CANNED_RESULTS[tool]["image_id"]}
    assert isinstance(result.content[0], ImageContent)
    assert json_text_of(result)["result"] == CANNED_RESULTS[tool]


async def test_export_image_never_overwrites_unless_told(call_tool: ToolCaller):
    result, requests = await call_tool("export_image", {"path": "C:/out/logo.png"})

    assert requests[0]["args"] == {"path": "C:/out/logo.png", "overwrite": False}
    assert len(requests) == 1  # no picture: exporting doesn't change the image
    assert result.structured_content == {"ok": True, "result": CANNED_RESULTS["export_image"]}


def test_export_image_docstring_names_every_file_type_the_bridge_takes():
    # The model only knows .svg works if the docstring says so; keep the two in step.
    docstring = export_image.__doc__ or ""
    exported = bridge_constant("EXPORT_TYPES")
    assert isinstance(exported, tuple)
    assert ".svg" in exported
    assert [ext for ext in exported if ext not in docstring] == []


async def test_export_image_can_save_one_layer(call_tool: ToolCaller):
    args = {"path": "C:/out/brick_normal.png", "layer_id": 12}
    _, requests = await call_tool("export_image", args)

    assert requests[0]["args"] == {**args, "overwrite": False}


async def test_export_image_refuses_an_image_and_a_layer_together(call_tool: ToolCaller):
    args = {"path": "C:/out/a.png", "layer_id": 12, "image_id": 1}
    result, requests = await call_tool("export_image", args)

    assert result.structured_content is not None
    assert result.structured_content["ok"] is False
    assert requests == []


async def test_export_errors_are_passed_on(call_tool: ToolCaller):
    error = {"type": "FileExists", "message": "C:/out/logo.png already exists", "hint": "..."}

    async def refuse(request: JsonDict) -> bytes:
        return error_reply(request, error)

    result, _ = await call_tool("export_image", {"path": "C:/out/logo.png"}, reply=refuse)

    assert result.structured_content == {"ok": False, "error": error}


async def test_export_variants_sends_the_defaults_and_replies_without_a_picture(
    call_tool: ToolCaller,
):
    result, requests = await call_tool("export_variants", {"folder": "C:/out", "name": "logo"})

    assert requests[0]["args"] == {
        "folder": "C:/out",
        "name": "logo",
        "sizes": list(DEFAULT_VARIANT_SIZES),
        "transparent": False,
        "favicon": False,
        "overwrite": False,
    }
    assert len(requests) == 1  # no picture: exporting doesn't change the image
    assert result.structured_content == {"ok": True, "result": CANNED_RESULTS["export_variants"]}


async def test_export_variants_can_export_one_layer_with_a_favicon(call_tool: ToolCaller):
    args = {"folder": "C:/out", "name": "mark", "sizes": [64, 16], "favicon": True, "layer_id": 7}
    _, requests = await call_tool("export_variants", args)

    assert requests[0]["args"] == {**args, "transparent": False, "overwrite": False}


async def test_export_variants_refuses_an_image_and_a_layer_together(call_tool: ToolCaller):
    args = {"folder": "C:/out", "name": "logo", "layer_id": 7, "image_id": 1}
    result, requests = await call_tool("export_variants", args)

    assert result.structured_content is not None
    assert result.structured_content["ok"] is False
    assert requests == []


def test_server_and_bridge_have_the_same_variant_limits():
    # Two copies (the bridge can't import the server); the docstring promises these sizes.
    sizes = bridge_constant("DEFAULT_VARIANT_SIZES")
    assert isinstance(sizes, tuple)
    assert sizes == DEFAULT_VARIANT_SIZES
    assert bridge_constant("MAX_VARIANTS") == MAX_VARIANTS


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("open_image", {"path": ""}),
        ("export_image", {"path": ""}),
        ("export_variants", {"folder": "C:/out", "name": ""}),
        ("export_variants", {"folder": "C:/out", "name": "logo", "sizes": []}),
        ("export_variants", {"folder": "C:/out", "name": "logo", "sizes": [0]}),
        ("export_variants", {"folder": "C:/out", "name": "logo", "sizes": [9000]}),
        ("export_variants", {"folder": "C:/out", "name": "logo", "sizes": list(range(1, 22))}),
        ("export_variants", {"name": "logo"}),  # no folder
        ("resize_canvas", {"width": 0, "height": 10}),
        ("resize_canvas", {"width": 10}),
    ],
)
async def test_bad_values_are_refused_before_gimp(call_tool: ToolCaller, tool: str, args: JsonDict):
    result, requests = await call_tool(tool, args)

    assert result.is_error
    assert requests == []
