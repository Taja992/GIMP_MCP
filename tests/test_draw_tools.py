"""Tools that add things to an image (gimp_mcp/tools/draw.py): draw_shape, add_text.

(tests/test_draw.py is gimp-agent's draw.py.)
"""

import pytest
from helpers import ToolCaller, json_text_of
from mcp.types import ImageContent
from mock_bridge import (
    CANNED_RESULTS,
    DRAW_SHAPE_RESULT,
    PREVIEW_SIZE,
    JsonDict,
    error_reply,
    replying_to,
)

from gimp_mcp.app import MAX_ROUNDS
from gimp_mcp.geometry import smooth_controls
from gimp_mcp.guidance import auto_preview_text, placement_text

pytestmark = pytest.mark.anyio

ELLIPSE = {
    "shape": "ellipse",
    "x": 156,
    "y": 156,
    "width": 200,
    "height": 200,
    "fill_color": "#ffcc00",
    "name": "face",
}


async def test_draw_shape_sends_only_what_was_given(call_tool: ToolCaller):
    _, requests = await call_tool("draw_shape", ELLIPSE)

    assert requests[0]["cmd"] == "draw_shape"
    assert requests[0]["args"] == {**ELLIPSE, "stroke_width": 2}  # plus the default width


async def test_draw_shape_sends_points_as_pairs(call_tool: ToolCaller):
    line = {"shape": "line", "points": [[0, 0], [100, 50.5]], "stroke_color": "#000"}
    _, requests = await call_tool("draw_shape", line)

    assert requests[0]["args"]["points"] == [[0, 0], [100, 50.5]]


async def test_draw_shape_shows_the_image_it_drew_on(call_tool: ToolCaller):
    result, requests = await call_tool("draw_shape", ELLIPSE)

    assert [request["cmd"] for request in requests] == ["draw_shape", "export_preview"]
    assert requests[1]["args"] == {"image_id": DRAW_SHAPE_RESULT["image_id"]}  # not "newest"
    assert isinstance(result.content[0], ImageContent)
    info = json_text_of(result)
    assert info["result"] == DRAW_SHAPE_RESULT
    # The mock's picture is a 400x200 image; the ellipse's box is 156,156 200x200.
    placed = placement_text(DRAW_SHAPE_RESULT["box"], *PREVIEW_SIZE)
    assert info["next"] == auto_preview_text(1, MAX_ROUNDS, newest=False, placed=placed)


@pytest.mark.parametrize(
    ("tool", "args"),
    [("draw_shape", ELLIPSE), ("add_text", {"text": "Hello", "x": 226, "y": 232})],
)
async def test_shapes_and_text_say_where_they_landed(call_tool: ToolCaller, tool, args):
    result, _ = await call_tool(tool, args)

    box = CANNED_RESULTS[tool]["box"] if tool == "add_text" else DRAW_SHAPE_RESULT["box"]
    assert placement_text(box, *PREVIEW_SIZE) in json_text_of(result)["next"]


async def test_draw_shape_without_a_picture_is_still_ok(call_tool: ToolCaller):
    async def export_fails(request: JsonDict) -> bytes:
        return error_reply(request, {"type": "ExportFailed", "message": "could not write"})

    result, _ = await call_tool(
        "draw_shape", ELLIPSE, reply=replying_to("export_preview", export_fails)
    )

    info = json_text_of(result)
    assert info["ok"] is True  # the shape was drawn; there's just no picture
    assert info["no_preview"] == "could not write"


async def test_draw_shape_passes_on_gimp_errors_without_a_picture(call_tool: ToolCaller):
    error = {"type": "InvalidArgument", "message": "a line needs 'points'", "hint": "e.g."}

    async def refuse(request: JsonDict) -> bytes:
        return error_reply(request, error)

    result, requests = await call_tool("draw_shape", ELLIPSE, reply=refuse)

    assert [request["cmd"] for request in requests] == ["draw_shape"]  # no preview asked
    assert json_text_of(result) == {"ok": False, "error": error}


@pytest.mark.parametrize(
    "bad",
    [
        {"shape": "star"},
        {"fill_color": "yellow"},
        {"stroke_color": "#12345"},
        {"stroke_width": 0},
        {"stroke_width": 501},
        {"width": 0},
        {"name": ""},
        {"shape": "polygon", "points": [[1, 2, 3], [4, 5], [6, 7]]},
        {"shape": "line", "points": [[1, 2]]},
    ],
)
async def test_draw_shape_refuses_bad_values_before_gimp(call_tool: ToolCaller, bad: JsonDict):
    result, requests = await call_tool("draw_shape", {**ELLIPSE, **bad})

    assert result.is_error  # rejected by the SDK's argument check before our code runs
    assert requests == []  # nothing reached GIMP


@pytest.mark.parametrize("shape", ["curve", "closed_curve"])
async def test_curves_come_with_their_control_points(call_tool: ToolCaller, shape: str):
    smile = [[200, 270], [256, 300], [312, 270]]
    curve = {"shape": shape, "points": smile, "stroke_color": "#000000"}
    _, requests = await call_tool("draw_shape", curve)

    sent = requests[0]["args"]
    assert sent["points"] == smile  # still sent: the bridge checks them and reports the box
    assert sent["controls"] == smooth_controls(smile, closed=shape == "closed_curve")


async def test_straight_shapes_get_no_control_points(call_tool: ToolCaller):
    polygon = {"shape": "polygon", "points": [[0, 0], [9, 0], [5, 9]], "fill_color": "#fff"}
    _, requests = await call_tool("draw_shape", polygon)

    assert "controls" not in requests[0]["args"]


async def test_vector_shapes_are_sent_with_vector_true(call_tool: ToolCaller):
    _, requests = await call_tool("draw_shape", {**ELLIPSE, "vector": True})

    assert requests[0]["args"] == {**ELLIPSE, "stroke_width": 2, "vector": True}


async def test_vector_curves_still_come_with_their_control_points(call_tool: ToolCaller):
    wave = [[0, 50], [50, 0], [100, 50]]
    curve = {"shape": "curve", "points": wave, "stroke_color": "#000000", "vector": True}
    _, requests = await call_tool("draw_shape", curve)

    assert requests[0]["args"]["controls"] == smooth_controls(wave, closed=False)


# --- add_text ---


async def test_add_text_sends_its_defaults_and_shows_the_image(call_tool: ToolCaller):
    result, requests = await call_tool("add_text", {"text": "Hello", "y": 40})

    assert requests[0]["args"] == {
        "text": "Hello",
        "size": 48,
        "color": "#000000",
        "font": "Sans-serif",
        "y": 40,  # x left out: the bridge centers it
        "align": "left",
    }
    assert requests[1]["args"] == {"image_id": 1}
    assert isinstance(result.content[0], ImageContent)
    assert json_text_of(result)["result"] == CANNED_RESULTS["add_text"]


@pytest.mark.parametrize(
    ("given", "sent"),
    [
        ({"x": "center", "y": 40}, {"y": 40}),  # "center" isn't sent: the bridge centers it
        ({"x": None, "y": "center"}, {}),  # a sent null means the same
        ({"x": 10, "y": 0}, {"x": 10, "y": 0}),  # 0 is a real position
    ],
)
async def test_add_text_takes_center_as_a_position(
    call_tool: ToolCaller, given: JsonDict, sent: JsonDict
):
    _, requests = await call_tool("add_text", {"text": "Hello", **given})

    positions = {key: value for key, value in requests[0]["args"].items() if key in ("x", "y")}
    assert positions == sent


@pytest.mark.parametrize(
    "bad",
    [
        {"text": ""},
        {"size": 0},
        {"color": "black"},
        {"align": "justify"},
        {"box_width": 0},
        {"x": "middle"},  # only the word "center"
    ],
)
async def test_add_text_refuses_bad_values_before_gimp(call_tool: ToolCaller, bad: JsonDict):
    result, requests = await call_tool("add_text", {"text": "Hi", **bad})

    assert result.is_error
    assert requests == []


# --- fill ---


async def test_fill_sends_only_what_was_given_and_shows_the_image(call_tool: ToolCaller):
    result, requests = await call_tool("fill", {"color": "#87ceeb", "name": "sky"})

    assert requests[0] == {
        "id": requests[0]["id"],
        "cmd": "fill",
        "args": {"color": "#87ceeb", "name": "sky"},
    }
    assert requests[1]["cmd"] == "export_preview"
    assert isinstance(result.content[0], ImageContent)
    assert json_text_of(result)["result"] == CANNED_RESULTS["fill"]


async def test_fill_can_erase_on_a_layer(call_tool: ToolCaller):
    _, requests = await call_tool("fill", {"color": "transparent", "layer_id": 4})

    assert requests[0]["args"] == {"color": "transparent", "layer_id": 4}


async def test_fill_errors_come_back_without_a_picture(call_tool: ToolCaller):
    error = {"type": "InvalidArgument", "message": "erasing ('transparent') needs a 'layer_id'"}

    async def refuse(request: JsonDict) -> bytes:
        return error_reply(request, error)

    result, requests = await call_tool("fill", {"color": "transparent"}, reply=refuse)

    assert [request["cmd"] for request in requests] == ["fill"]
    assert json_text_of(result) == {"ok": False, "error": error}


async def test_fill_with_a_pattern_adds_the_texture_check(call_tool: ToolCaller):
    result, requests = await call_tool("fill", {"pattern": "Bricks"})

    assert requests[0]["args"] == {"pattern": "Bricks"}
    assert "tiles=2" in json_text_of(result)["next"]


async def test_fill_with_a_color_has_no_texture_check(call_tool: ToolCaller):
    result, _ = await call_tool("fill", {"color": "#87ceeb"})

    assert "tiles=2" not in json_text_of(result)["next"]


@pytest.mark.parametrize("args", [{}, {"color": "#ffffff", "pattern": "Bricks"}])
async def test_fill_needs_exactly_one_of_color_and_pattern(call_tool: ToolCaller, args: JsonDict):
    result, requests = await call_tool("fill", args)

    assert json_text_of(result)["ok"] is False
    assert requests == []


@pytest.mark.parametrize(
    "args", [{"color": "blue"}, {"color": "#12345"}, {"color": "#fff", "name": ""}]
)
async def test_fill_refuses_bad_values_before_gimp(call_tool: ToolCaller, args: JsonDict):
    result, requests = await call_tool("fill", args)

    assert result.is_error
    assert requests == []


# --- draw_gradient ---


async def test_draw_gradient_defaults_to_linear_and_shows_the_image(call_tool: ToolCaller):
    result, requests = await call_tool(
        "draw_gradient", {"colors": ["#1e3c72", "#87ceeb"], "name": "sky"}
    )

    assert requests[0]["args"] == {
        "colors": ["#1e3c72", "#87ceeb"],
        "shape": "linear",
        "name": "sky",  # no start/end: the bridge goes top to bottom
    }
    assert requests[1]["cmd"] == "export_preview"
    assert isinstance(result.content[0], ImageContent)
    assert json_text_of(result)["result"] == CANNED_RESULTS["draw_gradient"]


async def test_draw_gradient_sends_points_and_shape(call_tool: ToolCaller):
    args = {
        "colors": ["#ffffffff", "#ffffff00"],
        "shape": "radial",
        "start": [256, 256],
        "end": [256, 100],
    }
    _, requests = await call_tool("draw_gradient", args)

    assert requests[0]["args"] == args


@pytest.mark.parametrize(
    "bad",
    [
        {"colors": ["#fff"]},  # one color
        {"colors": ["#fff", "black"]},
        {"colors": ["#fff"] * 17},
        {"colors": ["#fff", "#000"], "shape": "diamond"},
        {"colors": ["#fff", "#000"], "start": [1, 2, 3]},
    ],
)
async def test_draw_gradient_refuses_bad_values_before_gimp(call_tool: ToolCaller, bad: JsonDict):
    result, requests = await call_tool("draw_gradient", bad)

    assert result.is_error
    assert requests == []
