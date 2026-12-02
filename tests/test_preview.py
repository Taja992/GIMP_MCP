import base64
import io
import json
from pathlib import Path

import pytest
from mcp import Client
from mcp.types import ImageContent, TextContent
from mock_bridge import (
    PREVIEW_SIZE,
    JsonDict,
    MockBridge,
    export_preview_result,
    write_temp_png,
)
from PIL import Image

from gimp_mcp.guidance import checklist_text
from gimp_mcp.imaging import (
    CHECKER_DARK,
    CHECKER_LIGHT,
    CHECKER_SQUARE,
    grid_step,
    make_preview,
)
from gimp_mcp.server import DEFAULT_PREVIEW_SIZE, MAX_ROUNDS, server

pytestmark = pytest.mark.anyio


def png_of(size: tuple[int, int], color: tuple[int, ...]) -> bytes:
    """A one-color RGBA PNG, as bytes."""
    output = io.BytesIO()
    Image.new("RGBA", size, color).save(output, format="PNG")
    return output.getvalue()


def open_png(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))


# ---------------------------------------------------------------- make_preview


def test_big_image_shrinks_keeping_its_shape():
    preview = make_preview(png_of((2000, 1000), (255, 0, 0, 255)), max_size=768)

    assert (preview.width, preview.height) == (768, 384)
    assert open_png(preview.png).size == (768, 384)


def test_small_image_is_not_enlarged():
    preview = make_preview(png_of((100, 50), (255, 0, 0, 255)), max_size=768)

    assert (preview.width, preview.height) == (100, 50)


def test_opaque_image_keeps_its_colors():
    image = open_png(make_preview(png_of((64, 64), (255, 0, 0, 255)), max_size=768).png)

    assert image.mode == "RGB"
    assert image.getpixel((10, 10)) == (255, 0, 0)


def test_transparent_areas_show_a_checkerboard_not_black():
    image = open_png(make_preview(png_of((64, 64), (0, 0, 0, 0)), max_size=768).png)

    assert image.mode == "RGB"
    assert image.getpixel((0, 0)) == CHECKER_LIGHT
    assert image.getpixel((CHECKER_SQUARE, 0)) == CHECKER_DARK  # the next square over


# ---------------------------------------------------------------- grid


@pytest.mark.parametrize(
    ("image_side", "preview_side", "expected"),
    [
        (768, 768, 100),  # lines at 100..700: 7 lines
        (1600, 768, 200),
        (2048, 768, 250),  # 250..2000: 8 lines
        (4096, 768, 500),
        (64, 64, 50),  # tiny preview: room for one line only
        (2000, 64, 1000),
    ],
)
def test_grid_step_is_a_round_number_with_few_lines(
    image_side: int, preview_side: int, expected: int
):
    assert grid_step(image_side, preview_side) == expected


WHITE = (255, 255, 255)


def test_no_grid_by_default():
    preview = make_preview(png_of((400, 200), (*WHITE, 255)), max_size=400)

    assert preview.grid_step is None
    assert open_png(preview.png).getpixel((50, 125)) == WHITE


def test_grid_lines_are_drawn_every_step():
    preview = make_preview(png_of((400, 200), (*WHITE, 255)), max_size=400, grid=True)
    image = open_png(preview.png)

    assert preview.grid_step == 50
    assert image.getpixel((50, 125)) != WHITE  # vertical line at x=50
    assert image.getpixel((75, 125)) == WHITE  # between lines
    assert image.getpixel((200, 100)) != WHITE  # horizontal line at y=100


def test_grid_is_in_image_pixels_not_preview_pixels():
    # 800x400 shown at 400x200 (scale 2): the line for image x=100 is at preview x=50.
    preview = make_preview(png_of((800, 400), (*WHITE, 255)), max_size=400, grid=True)
    image = open_png(preview.png)

    assert preview.grid_step == 100
    assert image.getpixel((50, 125)) != WHITE
    assert image.getpixel((75, 125)) == WHITE


# ---------------------------------------------------------------- get_preview tool


@pytest.fixture
async def mcp_client(bridge: MockBridge, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GIMP_MCP_PORT", str(bridge.port))
    async with Client(server, raise_exceptions=True) as client:
        yield client


async def preview_against(reply_result: JsonDict, monkeypatch: pytest.MonkeyPatch, **arguments):
    """Call get_preview against a mock bridge that answers export_preview with `reply_result`."""

    async def reply(request: JsonDict) -> bytes | None:
        return json.dumps({"id": request["id"], **reply_result}).encode()

    plugin = MockBridge(reply)
    await plugin.start()
    try:
        monkeypatch.setenv("GIMP_MCP_PORT", str(plugin.port))
        async with Client(server, raise_exceptions=True) as client:
            return await client.call_tool("get_preview", arguments)
    finally:
        await plugin.stop()


def info_of(result) -> JsonDict:
    """The JSON info text block of a get_preview result."""
    [text] = [block for block in result.content if isinstance(block, TextContent)]
    return json.loads(text.text)


async def test_returns_a_picture_and_info(mcp_client: Client):
    result = await mcp_client.call_tool("get_preview", {})

    image_block = result.content[0]
    assert isinstance(image_block, ImageContent)
    assert image_block.mime_type == "image/png"
    assert open_png(base64.b64decode(image_block.data)).size == PREVIEW_SIZE  # 400 px < 768
    assert info_of(result) == {
        "ok": True,
        "result": {
            "image_id": 1,
            "width": 400,
            "height": 200,
            "preview_width": 400,
            "preview_height": 200,
            "scale": 1.0,
        },
        "next": checklist_text(MAX_ROUNDS),  # the change-look-fix checklist
    }


async def test_max_size_shrinks_and_reports_scale(mcp_client: Client):
    result = await mcp_client.call_tool("get_preview", {"max_size": 100})

    info = info_of(result)["result"]
    assert (info["preview_width"], info["preview_height"]) == (100, 50)
    assert info["scale"] == 4.0  # preview point (25, 10) is image point (100, 40)


async def test_grid_adds_grid_step_to_info(mcp_client: Client):
    result = await mcp_client.call_tool("get_preview", {"grid": True})

    assert info_of(result)["result"]["grid_step"] == 50  # mock image is 400x200


async def test_layer_id_is_sent_and_reported(bridge: MockBridge, mcp_client: Client):
    result = await mcp_client.call_tool("get_preview", {"layer_id": 4})

    assert bridge.requests[0]["args"] == {"layer_id": 4}
    assert info_of(result)["result"]["layer_id"] == 4
    assert isinstance(result.content[0], ImageContent)


async def test_whole_image_preview_has_no_layer_id(mcp_client: Client):
    result = await mcp_client.call_tool("get_preview", {})

    assert "layer_id" not in info_of(result)["result"]


async def test_image_id_is_sent_only_when_given(bridge: MockBridge, mcp_client: Client):
    await mcp_client.call_tool("get_preview", {})
    await mcp_client.call_tool("get_preview", {"image_id": 3})

    assert bridge.requests[0]["args"] == {}  # bridge picks the newest image
    assert bridge.requests[1]["args"] == {"image_id": 3}


async def test_default_size_is_used(monkeypatch: pytest.MonkeyPatch):
    big = (2000, 1000)
    result = await preview_against(
        {"ok": True, "result": export_preview_result(write_temp_png(big), big)}, monkeypatch
    )

    assert info_of(result)["result"]["preview_width"] == DEFAULT_PREVIEW_SIZE


async def test_temp_file_is_deleted(monkeypatch: pytest.MonkeyPatch):
    path = write_temp_png((10, 10))
    await preview_against(
        {"ok": True, "result": export_preview_result(path, (10, 10))}, monkeypatch
    )

    assert not path.exists()


async def test_bridge_error_comes_back_as_text(monkeypatch: pytest.MonkeyPatch):
    error = {"type": "NoImage", "message": "no image is open in GIMP", "hint": "Create one."}
    result = await preview_against({"ok": False, "error": error}, monkeypatch)

    assert not any(isinstance(block, ImageContent) for block in result.content)
    assert info_of(result) == {"ok": False, "error": error}


async def test_missing_file_is_a_clear_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    missing = tmp_path / "gone.png"
    result = await preview_against(
        {"ok": True, "result": export_preview_result(missing, (10, 10))}, monkeypatch
    )

    assert info_of(result)["error"]["type"] == "PreviewFailed"


async def test_file_that_is_not_an_image_is_a_clear_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    junk = tmp_path / "junk.png"
    junk.write_text("not a png")
    result = await preview_against(
        {"ok": True, "result": export_preview_result(junk, (10, 10))}, monkeypatch
    )

    assert info_of(result)["error"]["type"] == "PreviewFailed"
    assert not junk.exists()  # cleaned up even though it failed


async def test_out_of_range_max_size_is_rejected(mcp_client: Client):
    result = await mcp_client.call_tool("get_preview", {"max_size": 10_000})

    assert result.is_error
