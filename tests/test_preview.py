import base64
import io
from pathlib import Path

import pytest
from helpers import ToolCaller, json_text_of
from mcp import Client
from mcp.types import ImageContent
from mock_bridge import (
    PREVIEW_SIZE,
    JsonDict,
    MockBridge,
    ReplyFunction,
    error_reply,
    export_preview_result,
    ok_reply,
    write_temp_png,
)
from PIL import Image

from gimp_mcp import app
from gimp_mcp.app import MAX_ROUNDS
from gimp_mcp.config import DEFAULT_PREVIEW_SIZE, LITE, LITE_PREVIEW_SIZE, PREVIEW_SIZE_SETTING
from gimp_mcp.guidance import checklist_text
from gimp_mcp.imaging import (
    CHECKER_DARK,
    CHECKER_LIGHT,
    CHECKER_SQUARE,
    COMPARE_LABEL_HEIGHT,
    grid_step,
    make_comparison,
    make_preview,
)
from gimp_mcp.tools.look import auto_preview_size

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


def test_tiles_repeat_the_image_and_the_sheet_fits_max_size():
    picture = Image.new("RGBA", (400, 200), (255, 0, 0, 255))  # left half red...
    picture.paste((0, 0, 255, 255), (200, 0, 400, 200))  # ...right half blue
    output = io.BytesIO()
    picture.save(output, format="PNG")

    preview = make_preview(output.getvalue(), max_size=400, tiles=2)
    sheet = open_png(preview.png)

    assert (preview.width, preview.height) == (400, 200)  # 2x2 copies of 200x100
    assert sheet.getpixel((10, 10)) == (255, 0, 0)  # first copy, left half
    assert sheet.getpixel((150, 10)) == (0, 0, 255)  # first copy, right half
    assert sheet.getpixel((210, 10)) == (255, 0, 0)  # second copy starts again with red
    assert sheet.getpixel((10, 110)) == (255, 0, 0)  # copy below


def test_tiled_transparency_gets_one_unbroken_checkerboard():
    # Copies are 100 px wide, not a multiple of the 8 px squares. Preview x=104 is in
    # square 13 (dark); a checkerboard per copy would restart there with a light one.
    preview = make_preview(png_of((150, 150), (0, 0, 0, 0)), max_size=300, tiles=3)

    assert 104 // CHECKER_SQUARE % 2 == 1
    assert open_png(preview.png).getpixel((104, 0)) == CHECKER_DARK


def test_grid_and_tiles_together_are_refused():
    with pytest.raises(ValueError, match="grid"):
        make_preview(png_of((10, 10), (*WHITE, 255)), max_size=100, grid=True, tiles=2)


# ---------------------------------------------------------------- make_comparison

LABELS = ("checkpoint '1'", "now")


def test_identical_pictures_have_no_changed_box():
    picture = png_of((100, 80), (255, 0, 0, 255))
    comparison = make_comparison(picture, picture, max_size=400, labels=LABELS)

    assert comparison.same_size
    assert comparison.changed_box is None


def test_changed_box_surrounds_the_change_in_image_pixels():
    before = Image.new("RGBA", (100, 80), (255, 255, 255, 255))
    after = before.copy()
    after.paste((0, 0, 0, 255), (10, 20, 30, 25))  # a 20x5 black bar
    comparison = make_comparison(png_bytes(before), png_bytes(after), 400, LABELS)

    assert comparison.changed_box == (10, 20, 20, 5)


def test_hidden_color_under_full_transparency_is_not_a_change():
    before = png_of((50, 50), (255, 0, 0, 0))  # transparent "red"
    after = png_of((50, 50), (0, 0, 255, 0))  # transparent "blue": looks the same
    comparison = make_comparison(before, after, 400, LABELS)

    assert comparison.changed_box is None


def test_an_opacity_change_alone_is_a_change():
    before = png_of((50, 50), (0, 0, 0, 255))
    after = png_of((50, 50), (0, 0, 0, 128))  # same color, half see-through
    comparison = make_comparison(before, after, 400, LABELS)

    assert comparison.changed_box == (0, 0, 50, 50)


def test_different_sizes_get_no_changed_box():
    comparison = make_comparison(
        png_of((100, 80), (*WHITE, 255)), png_of((200, 80), (*WHITE, 255)), 400, LABELS
    )

    assert not comparison.same_size
    assert comparison.changed_box is None
    assert (comparison.before.width, comparison.after.width) == (100, 200)


@pytest.mark.parametrize(
    ("size", "layout"),
    [((400, 800), "side by side"), ((800, 200), "stacked"), ((500, 500), "side by side")],
)
def test_the_layout_shows_the_pictures_biggest(size: tuple[int, int], layout: str):
    picture = png_of(size, (*WHITE, 255))
    comparison = make_comparison(picture, picture, 400, LABELS)

    assert comparison.layout == layout
    assert max(comparison.width, comparison.height) <= 400  # same token cost as a preview


def test_side_by_side_puts_the_checkpoint_left_and_now_right():
    before, after = png_of((400, 400), (255, 0, 0, 255)), png_of((400, 400), (0, 0, 255, 255))
    comparison = make_comparison(before, after, 400, LABELS)
    sheet = open_png(comparison.png)
    middle = COMPARE_LABEL_HEIGHT + comparison.before.preview_height // 2

    assert sheet.getpixel((10, middle)) == (255, 0, 0)
    assert sheet.getpixel((comparison.width - 10, middle)) == (0, 0, 255)


def test_small_pictures_are_not_enlarged():
    picture = png_of((40, 30), (*WHITE, 255))
    comparison = make_comparison(picture, picture, 800, LABELS)

    assert (comparison.before.preview_width, comparison.before.preview_height) == (40, 30)


def test_a_long_label_is_cut_short_not_drawn_over_the_other_picture():
    before, after = png_of((400, 400), (*WHITE, 255)), png_of((400, 400), (*WHITE, 255))
    long_name = ("checkpoint '" + "x" * 200 + "'", "now")
    sheet = open_png(make_comparison(before, after, 400, long_name).png)
    gap_column = sheet.width // 2  # the gap between the pictures stays background

    assert {sheet.getpixel((gap_column, y)) for y in range(COMPARE_LABEL_HEIGHT)} == {(64, 64, 64)}


def png_bytes(picture: Image.Image) -> bytes:
    output = io.BytesIO()
    picture.save(output, format="PNG")
    return output.getvalue()


# ---------------------------------------------------------------- get_preview tool


def exporting(path: Path, size: tuple[int, int]) -> ReplyFunction:
    """A bridge whose export_preview says it saved `path`, an image of `size`."""

    async def reply(request: JsonDict) -> bytes:
        return ok_reply(request, export_preview_result(path, size))

    return reply


async def test_returns_a_picture_and_info(mcp_client: Client):
    result = await mcp_client.call_tool("get_preview", {})

    image_block = result.content[0]
    assert isinstance(image_block, ImageContent)
    assert image_block.mime_type == "image/png"
    assert open_png(base64.b64decode(image_block.data)).size == PREVIEW_SIZE  # 400 px < 768
    assert json_text_of(result) == {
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

    info = json_text_of(result)["result"]
    assert (info["preview_width"], info["preview_height"]) == (100, 50)
    assert info["scale"] == 4.0  # preview point (25, 10) is image point (100, 40)


async def test_grid_adds_grid_step_to_info(mcp_client: Client):
    result = await mcp_client.call_tool("get_preview", {"grid": True})

    assert json_text_of(result)["result"]["grid_step"] == 50  # mock image is 400x200


async def test_layer_id_is_sent_and_reported(bridge: MockBridge, mcp_client: Client):
    result = await mcp_client.call_tool("get_preview", {"layer_id": 4})

    assert bridge.requests[0]["args"] == {"layer_id": 4}
    assert json_text_of(result)["result"]["layer_id"] == 4
    assert isinstance(result.content[0], ImageContent)


async def test_whole_image_preview_has_no_layer_id(mcp_client: Client):
    result = await mcp_client.call_tool("get_preview", {})

    assert "layer_id" not in json_text_of(result)["result"]


async def test_image_id_is_sent_only_when_given(bridge: MockBridge, mcp_client: Client):
    await mcp_client.call_tool("get_preview", {})
    await mcp_client.call_tool("get_preview", {"image_id": 3})

    assert bridge.requests[0]["args"] == {}  # bridge picks the newest image
    assert bridge.requests[1]["args"] == {"image_id": 3}


async def test_default_size_is_used(call_tool: ToolCaller):
    big = (2000, 1000)
    result, _ = await call_tool("get_preview", {}, reply=exporting(write_temp_png(big), big))

    assert json_text_of(result)["result"]["preview_width"] == DEFAULT_PREVIEW_SIZE


async def test_the_preview_size_setting_changes_the_default(
    call_tool: ToolCaller, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv(PREVIEW_SIZE_SETTING, "300")
    big = (2000, 1000)

    result, _ = await call_tool("get_preview", {}, reply=exporting(write_temp_png(big), big))

    assert json_text_of(result)["result"]["preview_width"] == 300


async def test_max_size_still_beats_the_setting(
    call_tool: ToolCaller, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv(PREVIEW_SIZE_SETTING, "300")
    big = (2000, 1000)

    result, _ = await call_tool(
        "get_preview", {"max_size": 1000}, reply=exporting(write_temp_png(big), big)
    )

    assert json_text_of(result)["result"]["preview_width"] == 1000


async def test_the_lite_profile_makes_smaller_previews(
    call_tool: ToolCaller, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv(PREVIEW_SIZE_SETTING, raising=False)
    monkeypatch.setattr(app, "PROFILE", LITE)  # what GIMP_MCP_PROFILE=lite sets at startup
    big = (2000, 1000)

    result, _ = await call_tool("get_preview", {}, reply=exporting(write_temp_png(big), big))

    assert json_text_of(result)["result"]["preview_width"] == LITE_PREVIEW_SIZE


def test_automatic_pictures_are_two_thirds_of_the_preview_size():
    assert auto_preview_size(DEFAULT_PREVIEW_SIZE) == 512  # the size before the setting existed
    assert auto_preview_size(300) == 200


async def test_temp_file_is_deleted(call_tool: ToolCaller):
    path = write_temp_png((10, 10))
    await call_tool("get_preview", {}, reply=exporting(path, (10, 10)))

    assert not path.exists()


async def test_bridge_error_comes_back_as_text(call_tool: ToolCaller):
    error = {"type": "NoImage", "message": "no image is open in GIMP", "hint": "Create one."}

    async def no_image(request: JsonDict) -> bytes:
        return error_reply(request, error)

    result, _ = await call_tool("get_preview", {}, reply=no_image)

    assert not any(isinstance(block, ImageContent) for block in result.content)
    assert json_text_of(result) == {"ok": False, "error": error}


async def test_missing_file_is_a_clear_error(call_tool: ToolCaller, tmp_path: Path):
    missing = tmp_path / "gone.png"
    result, _ = await call_tool("get_preview", {}, reply=exporting(missing, (10, 10)))

    assert json_text_of(result)["error"]["type"] == "PreviewFailed"


async def test_file_that_is_not_an_image_is_a_clear_error(call_tool: ToolCaller, tmp_path: Path):
    junk = tmp_path / "junk.png"
    junk.write_text("not a png")
    result, _ = await call_tool("get_preview", {}, reply=exporting(junk, (10, 10)))

    assert json_text_of(result)["error"]["type"] == "PreviewFailed"
    assert not junk.exists()  # cleaned up even though it failed


async def test_image_too_large_for_pillow_is_a_clear_error(
    call_tool: ToolCaller, monkeypatch: pytest.MonkeyPatch
):
    # Pillow refuses images over ~179 million pixels with an error that isn't an OSError:
    # it once got past us as a raw SDK error. A lowered limit makes a small PNG "huge".
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
    path = write_temp_png((10, 10))
    result, _ = await call_tool("get_preview", {}, reply=exporting(path, (10, 10)))

    error = json_text_of(result)["error"]
    assert error["type"] == "PreviewFailed"
    assert "too many to preview" in error["message"]
    assert "gimp-image-scale" in error["hint"]


async def test_out_of_range_max_size_is_rejected(mcp_client: Client):
    result = await mcp_client.call_tool("get_preview", {"max_size": 10_000})

    assert result.is_error


async def test_tiles_report_scale_for_one_copy(mcp_client: Client):
    result = await mcp_client.call_tool("get_preview", {"tiles": 2})

    info = json_text_of(result)["result"]
    # 400x200 image, 2x2 sheet in 768 px: each copy is 384x192.
    assert (info["preview_width"], info["preview_height"]) == (768, 384)
    assert info["scale"] == round(400 / 384, 4)
    assert info["tiles"] == 2


async def test_grid_with_tiles_is_refused_before_gimp(bridge: MockBridge, mcp_client: Client):
    result = await mcp_client.call_tool("get_preview", {"grid": True, "tiles": 3})

    assert json_text_of(result)["error"]["type"] == "InvalidArgument"
    assert bridge.requests == []  # nothing was exported


async def test_out_of_range_tiles_are_rejected(mcp_client: Client):
    result = await mcp_client.call_tool("get_preview", {"tiles": 4})

    assert result.is_error


def exporting_checkpoint_and_now(
    before: tuple[tuple[int, int], tuple[int, ...]], now: tuple[tuple[int, int], tuple[int, ...]]
) -> ReplyFunction:
    """A bridge exporting a picture of `before` (size, color) for a checkpoint, else `now`."""

    async def reply(request: JsonDict) -> bytes:
        size, color = before if "checkpoint" in request["args"] else now
        result = export_preview_result(write_temp_png(size, color), size, image_id=7)
        return ok_reply(request, result)

    return reply


async def test_compare_exports_the_checkpoint_then_that_image_now(call_tool: ToolCaller):
    reply = exporting_checkpoint_and_now(
        ((100, 80), (255, 0, 0, 255)), ((100, 80), (0, 0, 255, 255))
    )
    result, requests = await call_tool("get_preview", {"compare": "before blur"}, reply=reply)

    assert [request["args"] for request in requests] == [
        {"checkpoint": "before blur"},
        {"image_id": 7},  # the checkpoint's image, not whatever is newest by then
    ]
    assert isinstance(result.content[0], ImageContent)
    info = json_text_of(result)
    assert info["next"] == checklist_text(MAX_ROUNDS)
    compared = info["result"]["compare"]
    assert compared["checkpoint"] == "before blur"
    assert compared["now_picture"]["width"] == 100
    assert info["result"]["changed_box"] == {"x": 0, "y": 0, "width": 100, "height": 80}


async def test_compare_without_changes_says_null(call_tool: ToolCaller):
    same = ((60, 60), (0, 255, 0, 255))
    result, _ = await call_tool(
        "get_preview", {"compare": "1"}, reply=exporting_checkpoint_and_now(same, same)
    )

    assert json_text_of(result)["result"]["changed_box"] is None


async def test_compare_of_different_sizes_leaves_out_the_changed_box(call_tool: ToolCaller):
    reply = exporting_checkpoint_and_now(((60, 60), (0, 0, 0, 255)), ((90, 60), (0, 0, 0, 255)))
    result, _ = await call_tool("get_preview", {"compare": "1"}, reply=reply)

    info = json_text_of(result)["result"]
    assert "changed_box" not in info
    assert (info["width"], info["height"]) == (90, 60)  # the image now


async def test_compare_deletes_both_temp_files(call_tool: ToolCaller):
    paths: list[Path] = []

    async def reply(request: JsonDict) -> bytes:
        paths.append(write_temp_png((10, 10)))
        return ok_reply(request, export_preview_result(paths[-1], (10, 10)))

    await call_tool("get_preview", {"compare": "1"}, reply=reply)

    assert len(paths) == 2
    assert not any(path.exists() for path in paths)


async def test_compare_with_an_unknown_checkpoint_passes_the_error_on(call_tool: ToolCaller):
    error = {"type": "InvalidArgument", "message": "image 1 has no checkpoint named 'x'"}

    async def refuse(request: JsonDict) -> bytes:
        return error_reply(request, error)

    result, requests = await call_tool("get_preview", {"compare": "x"}, reply=refuse)

    assert len(requests) == 1  # stops before exporting "now"
    assert json_text_of(result) == {"ok": False, "error": error}


@pytest.mark.parametrize("other", [{"grid": True}, {"tiles": 2}, {"layer_id": 4}])
async def test_compare_with_grid_tiles_or_layer_is_refused_before_gimp(
    bridge: MockBridge, mcp_client: Client, other: JsonDict
):
    result = await mcp_client.call_tool("get_preview", {"compare": "1", **other})

    assert json_text_of(result)["error"]["type"] == "InvalidArgument"
    assert bridge.requests == []
