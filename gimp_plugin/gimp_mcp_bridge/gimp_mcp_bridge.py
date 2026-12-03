#!/usr/bin/env python3
"""GIMP side of GIMP MCP: a plug-in that runs inside GIMP 3.2.

"Start Bridge" opens a socket on 127.0.0.1 and answers commands from the MCP
server, one newline-delimited JSON message at a time (see docs/ARCHITECTURE.md).
"Toggle Bridge Autostart" makes GIMP start the bridge by itself at every launch.

It waits with a blocking select() loop on one thread, like GIMP's own
Script-Fu Server. That only blocks this plug-in's process; GIMP stays usable.
"""

import collections
import contextlib
import difflib
import io
import json
import math
import platform
import re
import select
import shutil
import socket
import sys
import tempfile
import time
import traceback
import uuid
from collections.abc import Callable, Generator, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeGuard

import gi

# Pick which versions of GIMP's libraries to load *before* importing them.
gi.require_version("Gimp", "3.0")
gi.require_version("Gegl", "0.4")
gi.require_version("Babl", "0.1")
from gi.repository import Babl, Gegl, Gimp, Gio, GLib, GObject  # noqa: E402  (after require_version)

HOST = "127.0.0.1"  # this computer only; never reachable from the network
PORT = 10008
START_PROCEDURE = "python-fu-mcp-start-bridge"  # menu: Start Bridge
TOGGLE_PROCEDURE = "python-fu-mcp-toggle-autostart"  # menu: Toggle Bridge Autostart
AUTOSTART_PROCEDURE = "python-fu-mcp-autostart"  # no menu; GIMP runs it at every launch
SETTINGS_FILE_NAME = "gimp_mcp_bridge.json"  # saved in GIMP's user settings folder

# Reported by "ping" so the server can tell if this plug-in is out of date.
BRIDGE_VERSION = "0.1.0"  # must equal the version in pyproject.toml (a test checks)
PROTOCOL_VERSION = 24  # bump when commands or their arguments change (server checks)

JsonDict = dict[str, Any]


# ---------------------------------------------------------------- command handlers
# Each handler takes the request's "args" and returns the "result" dict.
# To report an expected failure with advice, raise CommandError.


class CommandError(Exception):
    """A command failed in a way we can explain; becomes an error reply with a hint."""

    def __init__(self, error_type: str, message: str, hint: str) -> None:  # hint required
        super().__init__(message)
        self.error_type = error_type
        self.hint = hint


def handle_ping(args: JsonDict) -> JsonDict:
    """Answer a health check, calling GIMP to prove the API works from here."""
    return {
        "pong": True,
        "bridge_version": BRIDGE_VERSION,
        "protocol_version": PROTOCOL_VERSION,
        "gimp_version": Gimp.version(),
        "python_version": platform.python_version(),
        "open_images": len(Gimp.get_images()),
    }


CODE_FILENAME = "<execute_python>"  # shows up in tracebacks, so we can find the model's lines


def handle_execute_python(args: JsonDict) -> JsonDict:
    """Run Python code inside GIMP; return what it printed and its `result` variable."""
    code = args.get("code")
    if not isinstance(code, str) or not code.strip():
        raise CommandError(
            "InvalidArgument",
            "'code' must be a non-empty string of Python code",
            'example args: {"code": "print(Gimp.version())"}',
        )

    # A fresh set of variables per call, with GIMP's libraries already imported.
    namespace: JsonDict = {"Gimp": Gimp, "Gegl": Gegl, "GLib": GLib, "Gio": Gio, "GObject": GObject}
    output = io.StringIO()
    try:
        # print() writes into `output`; Gegl.Color.new only takes hex while the code runs.
        with contextlib.redirect_stdout(output), hex_colors_only():
            exec(compile(code, CODE_FILENAME, "exec"), namespace)
    # Also catch SystemExit: if the code calls exit(), report it; don't stop the bridge.
    except (Exception, SystemExit) as error:
        message = "the code called exit()" if isinstance(error, SystemExit) else str(error)
        raise CommandError(
            type(error).__name__, message, describe_code_error(error, code, output.getvalue())
        ) from error
    finally:
        Gimp.displays_flush()  # show any changes in GIMP's windows

    return {"output": output.getvalue(), "result": to_json_value(namespace.get("result"))}


# GEGL doesn't fail on a color name it doesn't know ("orange", "grey", typos): it
# silently returns see-through cyan. So model code may only use hex colors.
HEX_COLOR = re.compile(
    r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})"
)  # #rgb #rrggbb #rrggbbaa
ORIGINAL_COLOR_NEW = Gegl.Color.new


class InvalidColorError(ValueError):
    """Model code asked for a color that isn't hex."""


def is_hex_color(value: object) -> bool:
    """True for hex colors: '#rgb', '#rrggbb' or '#rrggbbaa'."""
    return isinstance(value, str) and bool(HEX_COLOR.fullmatch(value))


def is_allowed_color(value: object) -> bool:
    """True for the colors Gegl.Color.new may take: hex or 'transparent'."""
    return is_hex_color(value) or value == "transparent"


def checked_color_new(value: object) -> Gegl.Color:
    """Gegl.Color.new that refuses anything but hex (or "transparent")."""
    if is_allowed_color(value):
        return ORIGINAL_COLOR_NEW(value)
    raise InvalidColorError(
        f"Gegl.Color.new({value!r}): colors must be hex, like '#ffa500' for orange "
        "('#rgb', '#rrggbb', '#rrggbbaa' or 'transparent'). Color names are refused "
        "because GEGL silently turns most of them into see-through cyan."
    )


@contextlib.contextmanager
def hex_colors_only() -> Generator[None]:
    """While active, Gegl.Color.new only takes hex (like Blender MCP's weak sandbox).

    Swaps the function on the class, then always puts the original back.
    """
    Gegl.Color.new = staticmethod(checked_color_new)
    try:
        yield
    finally:
        Gegl.Color.new = ORIGINAL_COLOR_NEW


def describe_code_error(error: BaseException, code: str, printed: str) -> str:
    """Say which line of the model's code failed, plus anything printed before it."""
    if isinstance(error, SyntaxError):
        line_number = error.lineno
    else:
        frames = [
            f for f in traceback.extract_tb(error.__traceback__) if f.filename == CODE_FILENAME
        ]
        line_number = frames[-1].lineno if frames else None

    hint = "Fix the code and try again."
    lines = code.splitlines()
    if line_number is not None and 1 <= line_number <= len(lines):
        hint = f"Failed at line {line_number}: {lines[line_number - 1].strip()}\n{hint}"
    if printed:
        hint += f"\nPrinted before the error:\n{printed}"
    return hint


def to_json_value(value: object) -> object:
    """Make `value` sendable as JSON; parts that aren't (e.g. a Gimp.Layer) become text."""
    try:
        return json.loads(json.dumps(value, default=repr))  # `default` is called for each odd part
    except ValueError:  # e.g. a list that contains itself
        return repr(value)


def require_int(value: object, name: str, example: int) -> int:
    """Return `value` if it's a whole number, or raise an InvalidArgument error for `name`."""
    if not isinstance(value, int) or isinstance(value, bool):  # bool is a kind of int
        raise CommandError(
            "InvalidArgument", f"'{name}' must be an integer", f'e.g. {{"{name}": {example}}}'
        )
    return value


def find_image(args: JsonDict) -> Gimp.Image:
    """Return the image named by args["image_id"], or the newest open image if none is given."""
    image_id = args.get("image_id")
    open_images = Gimp.get_images()  # newest first (verified on 3.2.6)
    if image_id is None:
        if not open_images:
            raise CommandError(
                "NoImage", "no image is open in GIMP", "Create or open an image first."
            )
        return open_images[0]

    image = Gimp.Image.get_by_id(require_int(image_id, "image_id", example=1))
    # get_by_id returns an object even for ids that don't exist; is_valid() tells the truth.
    if image is None or not image.is_valid():
        open_ids = ", ".join(str(i.get_id()) for i in open_images) or "none"
        raise CommandError(
            "InvalidArgument",
            f"no open image with id {image_id}",
            f"Open image ids: {open_ids}. Leave image_id out to use the newest image.",
        )
    return image


def find_layer(layer_id: object) -> Gimp.Layer:
    """Return the layer with this id (in any open image), or raise a helpful error."""
    # None for unknown ids and non-layers (verified)
    layer = Gimp.Layer.get_by_id(require_int(layer_id, "layer_id", example=4))
    if layer is None or not layer.is_valid():
        raise CommandError(
            "InvalidArgument",
            f"no layer with id {layer_id}",
            "Call get_image_state to see the layer ids of an image.",
        )
    return layer


def image_with_only(layer: Gimp.Layer) -> Gimp.Image:
    """A new temporary image, canvas-sized, holding a copy of `layer` at its position.

    The copy is shown as painted: visible, full opacity, normal mode, even if
    the original is hidden or faded. The original layer is not touched.
    """
    source = layer.get_image()
    alone = Gimp.Image.new(source.get_width(), source.get_height(), source.get_base_type())
    copy = Gimp.Layer.new_from_drawable(layer, alone)  # keeps the offsets; groups keep children
    alone.insert_layer(copy, None, 0)
    copy.set_visible(True)
    copy.set_opacity(100.0)
    copy.set_mode(Gimp.LayerMode.NORMAL)
    return alone


def handle_export_preview(args: JsonDict) -> JsonDict:
    """Save what the image (or one layer) looks like to a temporary PNG.

    Whole image: visible layers merged, on a duplicate. With "layer_id": only
    that layer, on a canvas the size of its image. With "checkpoint": how the
    image looked at that checkpoint (its snapshot, loaded as a temporary image).
    Either way the user's image and its undo history are untouched. The caller
    reads the file and deletes it.
    """
    layer_id = args.get("layer_id")
    checkpoint = args.get("checkpoint")
    if layer_id is not None and checkpoint is not None:
        raise CommandError(
            "InvalidArgument",
            "give 'layer_id' or 'checkpoint', not both",
            "Layer ids change when a checkpoint is restored, so a checkpoint shows the whole image.",
        )
    if layer_id is not None:
        layer = find_layer(layer_id)
        image = layer.get_image()
        copy = image_with_only(layer)
    else:
        image = find_image(args)
        copy = image.duplicate() if checkpoint is None else load_snapshot(image, checkpoint)
    width, height = copy.get_width(), copy.get_height()  # a checkpoint may have another size
    path = Path(tempfile.gettempdir()) / f"gimp_mcp_preview_{uuid.uuid4().hex}.png"
    try:
        merged = copy.merge_visible_layers(Gimp.MergeType.CLIP_TO_IMAGE)
        if merged is None:  # GIMP returns None when no layer is visible
            raise CommandError(
                "NothingVisible",
                f"image {image.get_id()} has no visible layers",
                "Make at least one layer visible, then try again.",
            )
        # The merged layer only covers the visible content; grow it back to the
        # full canvas so preview pixels line up with image coordinates.
        merged.resize_to_image_size()
        file = Gio.File.new_for_path(str(path))
        if not Gimp.file_save(Gimp.RunMode.NONINTERACTIVE, copy, file, None):
            path.unlink(missing_ok=True)  # don't leave a half-written PNG in the temp folder
            raise CommandError(
                "ExportFailed",
                f"GIMP could not write {path}",
                "The temp folder may be full or locked; try again.",
            )
    finally:
        copy.delete()  # free the duplicate, even if something failed
    result: JsonDict = {
        "image_id": image.get_id(),
        "width": width,
        "height": height,
        "path": str(path),
    }
    if layer_id is not None:
        result["layer_id"] = layer_id
    if checkpoint is not None:
        result["checkpoint"] = checkpoint
    return result


MAX_CANVAS_SIZE = (
    8192  # px per side; big enough for 8K Blender textures (server has the same limit)
)


def require_size(value: object, name: str) -> int:
    """Return `value` if it's a whole number from 1 to MAX_CANVAS_SIZE, else raise InvalidArgument."""
    size = require_int(value, name, example=512)
    if not 1 <= size <= MAX_CANVAS_SIZE:
        raise CommandError(
            "InvalidArgument",
            f"'{name}' must be from 1 to {MAX_CANVAS_SIZE} pixels, not {size}",
            f'e.g. {{"{name}": 512}}',
        )
    return size


@contextlib.contextmanager
def user_context_kept() -> Generator[None]:
    """Change GIMP's colors, brush and line settings freely; the user's come back after.

    context_push saves them and context_pop restores them (verified), like a C#
    `using` block whose Dispose puts the old values back.
    """
    Gimp.context_push()
    try:
        yield
    finally:
        Gimp.context_pop()


def use_paint_color(color: str) -> None:
    """Paint in `color` from now on, see-through part included. Call inside user_context_kept().

    GIMP ignores a color's alpha when it fills or strokes; only the paint opacity makes
    paint see-through (verified). So "#ff000080" sets red at 50% opacity. The only
    place that sets the paint color (guard in test_gimp_traps.py).
    """
    gegl_color = Gegl.Color.new(color)
    Gimp.context_set_foreground(gegl_color)
    plain_paint(opacity=gegl_color.get_rgba()[3] * 100.0)  # (r, g, b, alpha 0-1)


def plain_paint(opacity: float) -> None:
    """Paint at this opacity in the normal blend mode, whatever the user had set.

    The user's paint mode (e.g. Multiply) would otherwise change our fills.
    Call inside user_context_kept().
    """
    Gimp.context_set_opacity(opacity)
    Gimp.context_set_paint_mode(Gimp.LayerMode.NORMAL)


def handle_create_canvas(args: JsonDict) -> JsonDict:
    """Make a new image with one "Background" layer filled with a color, and show it.

    Setting up a new image isn't an undo step (like File > New), and the user's
    foreground color is left as it was.
    """
    width = require_size(args.get("width"), "width")
    height = require_size(args.get("height"), "height")
    background = args.get("background", "#ffffff")
    if not is_allowed_color(background):
        raise CommandError(
            "InvalidArgument",
            f"'background' must be a hex color or 'transparent', not {background!r}",
            'e.g. {"background": "#ffffff"} ("#rgb", "#rrggbb", "#rrggbbaa" or "transparent")',
        )

    transparent = background == "transparent"
    # A see-through color needs a layer with alpha to show it.
    see_through = transparent or Gegl.Color.new(background).get_rgba()[3] < 1
    image = Gimp.Image.new(width, height, Gimp.ImageBaseType.RGB)
    try:
        image.undo_disable()  # the setup below isn't something to undo
        layer = Gimp.Layer.new(
            image,
            "Background",
            width,
            height,
            Gimp.ImageType.RGBA_IMAGE if see_through else Gimp.ImageType.RGB_IMAGE,
            100.0,
            Gimp.LayerMode.NORMAL,
        )
        image.insert_layer(layer, None, 0)
        if transparent:
            layer.fill(Gimp.FillType.TRANSPARENT)
        else:
            with user_context_kept():
                use_paint_color(background)
                layer.edit_fill(Gimp.FillType.FOREGROUND)  # layer.fill ignores opacity
        image.undo_enable()
        image.clean_all()  # nothing to save yet, like a fresh File > New image
    except Exception:
        image.delete()  # don't leave a half-made image behind
        raise

    window = open_window(image)  # a window, so the user can watch the work
    Gimp.displays_flush()
    return {
        "image_id": image.get_id(),
        "layer_id": layer.get_id(),
        "width": width,
        "height": height,
        "window": window,
    }


# ---------------------------------------------------------------- draw_shape

BOX_SHAPES = ("rectangle", "ellipse")  # placed with x, y, width, height (top-left box)
POINT_SHAPES = ("line", "polygon", "curve", "closed_curve")  # placed with points
OPEN_SHAPES = ("line", "curve")  # don't loop back: outline only, no fill
CURVE_SHAPES = ("curve", "closed_curve")  # come with "controls" (the server works them out)
BOX_KEYS = ("x", "y", "width", "height")
MAX_STROKE_WIDTH = 500  # px (the server has the same limit)
MAX_NAME_LENGTH = 100


def optional_hex(args: JsonDict, name: str) -> str | None:
    """args[name] if it's a hex color, None if it's left out; anything else is refused."""
    value = args.get(name)
    if value is None:
        return None
    if not is_hex_color(value):
        raise CommandError(
            "InvalidArgument",
            f"'{name}' must be a hex color like '#ff0000', not {value!r}",
            "Use '#rgb', '#rrggbb' or '#rrggbbaa'; color names are refused.",
        )
    return value


def is_point(value: object) -> TypeGuard[list[int | float]]:
    """True for an [x, y] pair of numbers (and then the type checker knows it's a list)."""
    return (
        isinstance(value, list)
        and len(value) == 2
        and all(isinstance(v, int | float) and not isinstance(v, bool) for v in value)
    )


def read_points(args: JsonDict, shape: str) -> list[list[float]]:
    """args["points"]: the [x, y] points a line, polygon or curve goes through."""
    points = args.get("points")
    minimum = 2 if shape == "line" else 3
    if not isinstance(points, list) or len(points) < minimum or not all(map(is_point, points)):
        raise CommandError(
            "InvalidArgument",
            f"a {shape} needs 'points': a list of at least {minimum} [x, y] pairs",
            'e.g. {"points": [[10, 10], [200, 10], [100, 150]]}',
        )
    return [[float(x), float(y)] for x, y in points]


def read_controls(args: JsonDict, points: list[list[float]]) -> list[list[float]]:
    """args["controls"]: a curve's Bezier control points, 3 per point.

    Each three are (handle before, the point, handle after); the MCP server works
    them out from the points (geometry.smooth_controls).
    """
    controls = args.get("controls")
    if (
        not isinstance(controls, list)
        or len(controls) != 3 * len(points)
        or not all(map(is_point, controls))
    ):
        raise CommandError(
            "InvalidArgument",
            f"a curve needs 'controls': 3 [x, y] pairs per point ({3 * len(points)} here)",
            "The MCP server's draw_shape tool adds them; send curves through it.",
        )
    return [[float(x), float(y)] for x, y in controls]


def read_shape_args(args: JsonDict) -> tuple[str, str | None, str | None, int]:
    """Check shape, colors and outline width; return them. Changes nothing in GIMP."""
    shape = args.get("shape")
    if shape not in BOX_SHAPES + POINT_SHAPES:
        raise CommandError(
            "InvalidArgument",
            f"unknown shape {shape!r}",
            f"Use one of: {', '.join(BOX_SHAPES + POINT_SHAPES)}.",
        )
    fill = optional_hex(args, "fill_color")
    stroke = optional_hex(args, "stroke_color")
    if shape in OPEN_SHAPES and (stroke is None or fill is not None):
        raise CommandError(
            "InvalidArgument",
            f"a {shape} needs 'stroke_color' and no 'fill_color' (it doesn't loop back)",
            f'e.g. {{"shape": "{shape}", "points": [[0, 0], [50, 40], [100, 0]], '
            '"stroke_color": "#000000"}. To fill, use polygon or closed_curve.',
        )
    if fill is None and stroke is None:
        raise CommandError(
            "InvalidArgument",
            "give 'fill_color', 'stroke_color' (the outline) or both",
            'e.g. {"fill_color": "#ffcc00", "stroke_color": "#000000"}',
        )
    width = require_int(args.get("stroke_width", 2), "stroke_width", example=2)
    if not 1 <= width <= MAX_STROKE_WIDTH:
        raise CommandError(
            "InvalidArgument",
            f"'stroke_width' must be from 1 to {MAX_STROKE_WIDTH} pixels, not {width}",
            'e.g. {"stroke_width": 4}',
        )
    if shape in BOX_SHAPES:
        not_for_shape: tuple[str, ...] = ("points", "controls")
    elif shape in CURVE_SHAPES:
        not_for_shape = BOX_KEYS
    else:
        not_for_shape = (*BOX_KEYS, "controls")
    wrong_keys = [key for key in not_for_shape if key in args]
    if wrong_keys:  # e.g. points for an ellipse: say how this shape is placed
        uses = "x, y, width, height" if shape in BOX_SHAPES else "points"
        raise CommandError(
            "InvalidArgument",
            f"a {shape} is placed with {uses}, not {', '.join(wrong_keys)}",
            "rectangle/ellipse: x, y, width, height; line/polygon/curve/closed_curve: points.",
        )
    return shape, fill, stroke, width


def read_name(args: JsonDict) -> str | None:
    """args["name"] if given (1 to MAX_NAME_LENGTH characters), else None."""
    name = args.get("name")
    if name is not None and (not isinstance(name, str) or not 0 < len(name) <= MAX_NAME_LENGTH):
        raise CommandError(
            "InvalidArgument",
            f"'name' must be text of 1 to {MAX_NAME_LENGTH} characters",
            'e.g. {"name": "left eye"}',
        )
    return name


def paint_target(args: JsonDict, default_name: str) -> tuple[Gimp.Image, Gimp.Layer | None, str]:
    """The image to paint in, the layer to paint on (None = make a new one) and its name."""
    name = read_name(args)
    layer_id = args.get("layer_id")
    if layer_id is None:
        return find_image(args), None, name or default_name
    if name is not None:
        raise CommandError(
            "InvalidArgument",
            "'name' names a new layer, so it can't be used with 'layer_id'",
            "Leave out layer_id to draw on a new layer with this name.",
        )
    layer = find_layer(layer_id)
    if layer.is_group():
        raise CommandError(
            "InvalidArgument",
            f"layer {layer_id} is a layer group, which can't be painted on",
            "Use the id of one of its layers (see get_image_state), or leave out layer_id.",
        )
    return layer.get_image(), layer, layer.get_name()


@contextlib.contextmanager
def selection_kept(image: Gimp.Image) -> Generator[None]:
    """Use selections freely inside; the user's selection (or none) comes back after."""
    saved = None if Gimp.Selection.is_empty(image) else Gimp.Selection.save(image)
    try:
        yield
    finally:
        if saved is None:
            Gimp.Selection.none(image)
        else:
            image.select_item(Gimp.ChannelOps.REPLACE, saved)
            image.remove_channel(saved)  # Selection.save left it in the Channels panel


def paint(layer: Gimp.Layer, color: str, stroke: bool) -> None:
    """Fill (or outline, if `stroke`) the current selection on `layer` in `color`."""
    use_paint_color(color)
    if stroke:
        layer.edit_stroke_selection()
    else:
        layer.edit_fill(Gimp.FillType.FOREGROUND)


def draw_box_shape(
    layer: Gimp.Layer,
    shape: str,
    box: tuple[int, int, int, int],
    fill: str | None,
    stroke: str | None,
    width: int,
) -> None:
    """A rectangle or ellipse filling the box; its outline stays inside the box."""
    image = layer.get_image()
    select = image.select_rectangle if shape == "rectangle" else image.select_ellipse
    x, y, w, h = box
    if fill is not None:
        select(Gimp.ChannelOps.REPLACE, x, y, w, h)
        paint(layer, fill, stroke=False)
    if stroke is not None:
        if width * 2 >= min(w, h):  # the outline covers the whole shape
            select(Gimp.ChannelOps.REPLACE, x, y, w, h)
            paint(layer, stroke, stroke=False)
        else:  # GIMP centers the outline on the edge, so move the edge in by half
            half = width / 2
            select(Gimp.ChannelOps.REPLACE, x + half, y + half, w - width, h - width)
            paint(layer, stroke, stroke=True)


def add_path(image: Gimp.Image, name: str, controls: list[list[float]], closed: bool) -> Gimp.Path:
    """A new path in the image through Bezier control points, 3 per point.

    Each three are (handle before, the point, handle after); straight segments
    repeat the point as its own handles.
    """
    path = Gimp.Path.new(image, name)
    image.insert_path(path, None, 0)
    flat = [value for point in controls for value in point]  # GIMP wants x1, y1, x2, ...
    try:
        path.stroke_new_from_points(Gimp.PathStrokeType.BEZIER, flat, closed)
    except Exception:
        image.remove_path(path)  # don't leave an empty path behind
        raise
    return path


def box_path(
    image: Gimp.Image, name: str, shape: str, box: tuple[float, float, float, float]
) -> Gimp.Path:
    """A closed path around the box x, y, w, h: a rectangle, or the ellipse inside it."""
    x, y, w, h = box
    if shape == "ellipse":
        path = Gimp.Path.new(image, name)
        image.insert_path(path, None, 0)
        path.bezier_stroke_new_ellipse(x + w / 2, y + h / 2, w / 2, h / 2, 0.0)  # center, radii
        return path
    corners = [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]
    return add_path(image, name, [corner for corner in corners for _ in range(3)], closed=True)


def draw_point_shape(
    layer: Gimp.Layer,
    shape: str,
    controls: list[list[float]],
    fill: str | None,
    stroke: str | None,
) -> None:
    """A line, polygon or curve along a GIMP path; outlines are centered on it.

    `controls` are the path's Bezier control points, 3 per point (handle before, the
    point, handle after). Closed shapes are filled by turning the path into a selection.
    """
    image = layer.get_image()
    path = add_path(image, shape, controls, closed=shape not in OPEN_SHAPES)
    try:
        if fill is not None:  # closed shapes only (read_shape_args refuses the others)
            image.select_item(Gimp.ChannelOps.REPLACE, path)
            paint(layer, fill, stroke=False)
        if stroke is not None:
            Gimp.Selection.none(image)  # a selection would clip the stroke
            use_paint_color(stroke)
            layer.edit_stroke_item(path)
    finally:
        image.remove_path(path)


def is_see_through(color: str) -> bool:
    """True for a hex color with a see-through part ('#rrggbbaa' with aa below ff)."""
    return len(color) == 9 and color[7:].lower() != "ff"


def read_vector(args: JsonDict, fill: str | None, stroke: str | None) -> bool:
    """args["vector"], after checking that the other arguments fit a vector shape."""
    vector = read_flag(args, "vector")
    if not vector:
        return False
    if args.get("layer_id") is not None:
        raise CommandError(
            "InvalidArgument",
            "a vector shape is always a new layer, so 'vector' can't be used with 'layer_id'",
            "Leave out layer_id (give 'name' to name the new layer), or leave out vector.",
        )
    see_through = [c for c in (fill, stroke) if c is not None and is_see_through(c)]
    if see_through:
        raise CommandError(
            "InvalidArgument",
            f"vector shapes take solid colors, not {see_through[0]}: GIMP ignores the "
            "see-through part there",
            "Use the solid color (#rrggbb), then update_layer(layer_id=..., opacity=50) "
            "to fade the whole shape.",
        )
    return True


def draw_vector_shape(
    image: Gimp.Image,
    name: str,
    shape: str,
    box: tuple[int, int, int, int],
    controls: list[list[float]],
    fill: str | None,
    stroke: str | None,
    width: int,
) -> Gimp.Layer:
    """The shape as a GIMP vector layer on top: it stays editable and sharp when scaled.

    Box shapes are placed by `box`, the others by `controls`. The layer is named after
    its path, which stays in the image's Paths (GIMP's way). Box outlines stay inside
    the box, as in draw_box_shape.
    """
    if shape in BOX_SHAPES:
        x, y, w, h = box
        if stroke is not None and width * 2 >= min(w, h):  # the outline covers the shape
            fill, stroke, inset = stroke, None, 0.0
        else:  # the outline is centered on the path: move the path in by half its width
            inset = width / 2 if stroke is not None else 0.0
        path = box_path(image, name, shape, (x + inset, y + inset, w - 2 * inset, h - 2 * inset))
    else:
        path = add_path(image, name, controls, closed=shape not in OPEN_SHAPES)
    layer = Gimp.VectorLayer.new(image, path)
    image.insert_layer(layer, None, 0)
    layer.set_enable_fill(False)  # a new vector layer starts with a white fill and black outline
    layer.set_enable_stroke(False)
    set_vector_style(layer, fill=fill, stroke=stroke, width=width if stroke else None)
    return layer


def set_vector_style(
    layer: Gimp.VectorLayer,
    fill: str | None = None,
    stroke: str | None = None,
    width: float | None = None,
) -> None:
    """Turn on and set a vector layer's fill color, outline color and/or outline width.

    Only what's given changes. Ends with refresh(): a wider outline only grows the
    layer after it (verified; guard in tests/test_gimp_traps.py).
    """
    if fill is not None:
        layer.set_enable_fill(True)
        layer.set_fill_color(Gegl.Color.new(fill))
    if stroke is not None:
        layer.set_enable_stroke(True)
        layer.set_stroke_color(Gegl.Color.new(stroke))
    if width is not None:
        layer.set_stroke_width(float(width))
    layer.refresh()


def handle_draw_shape(args: JsonDict) -> JsonDict:
    """Draw a rectangle, ellipse, line, polygon or curve on a new layer (or on layer_id).

    vector=true makes a GIMP vector layer instead of pixels. One undo step. The
    user's colors, line settings and selection are kept.
    """
    shape, fill, stroke, width = read_shape_args(args)
    vector = read_vector(args, fill, stroke)
    if shape in BOX_SHAPES:
        x, y = (require_int(args.get(k), k, example=10) for k in ("x", "y"))
        box = (
            x,
            y,
            require_size(args.get("width"), "width"),
            require_size(args.get("height"), "height"),
        )
        controls: list[list[float]] = []
    else:
        points = read_points(args, shape)
        if shape in CURVE_SHAPES:
            controls = read_controls(args, points)
        else:  # straight segments: both handles on the point itself
            controls = [point for point in points for _ in range(3)]
        xs, ys = [x for x, _ in points], [y for _, y in points]
        box = (round(min(xs)), round(min(ys)), round(max(xs) - min(xs)), round(max(ys) - min(ys)))
    image, layer, name = paint_target(args, default_name=shape)

    with one_undo_step(image):
        if vector:
            layer = draw_vector_shape(image, name, shape, box, controls, fill, stroke, width)
        else:
            if layer is None:
                layer = new_layer(image, name)
            with user_context_kept(), selection_kept(image):
                Gimp.context_set_antialias(True)  # smooth edges (selections read it when made)
                Gimp.context_set_line_width_unit(Gimp.Unit.pixel())
                Gimp.context_set_line_width(float(width))
                Gimp.context_set_stroke_method(Gimp.StrokeMethod.LINE)
                if shape in BOX_SHAPES:
                    draw_box_shape(layer, shape, box, fill, stroke, width)
                else:
                    draw_point_shape(layer, shape, controls, fill, stroke)
    return {
        "image_id": image.get_id(),
        "layer_id": layer.get_id(),
        "layer_name": layer.get_name(),  # GIMP adds " #1" to a repeated name
        "shape": shape,
        "box": dict(zip(BOX_KEYS, box, strict=True)),
        "vector": vector,
        **became_pixels(layer),  # drawing on a vector layer with layer_id makes it pixels
    }


def find_pattern(name: object) -> Gimp.Pattern:
    """GIMP's pattern with this exact name, or InvalidArgument listing close (or all) names."""
    pattern = Gimp.Pattern.get_by_name(name) if isinstance(name, str) and name else None
    if pattern is None:
        word = name.split()[0] if isinstance(name, str) and name.strip() else ""
        close = [p.get_name() for p in Gimp.patterns_get_list(word)] if word else []
        names = close or [p.get_name() for p in Gimp.patterns_get_list("")]
        raise CommandError(
            "InvalidArgument",
            f"no pattern named {name!r}",
            f"{'Close names' if close else 'Patterns'}: {', '.join(names)}.",
        )
    return pattern


def fill_with_pattern(layer: Gimp.Layer, pattern: Gimp.Pattern) -> JsonDict:
    """Fill the selection (or the layer) with a pattern; what the reply says about it.

    GIMP's Edit > Fill with Pattern: the pattern repeats from the layer's top-left
    corner, so a canvas-sized layer repeats evenly as a texture only when the
    pattern's size divides the canvas (verified).
    """
    with user_context_kept():
        plain_paint(opacity=100.0)
        Gimp.context_set_pattern(pattern)
        layer.edit_fill(Gimp.FillType.PATTERN)
    _, width, height, _ = pattern.get_info()  # (ok, width, height, bytes per pixel)
    image = layer.get_image()
    _, x, y = layer.get_offsets()
    canvas = (image.get_width(), image.get_height())
    covers = (x, y) == (0, 0) and (layer.get_width(), layer.get_height()) == canvas
    return {
        "pattern": pattern.get_name(),
        "pattern_size": {"width": width, "height": height},
        "repeats_evenly": covers and canvas[0] % width == 0 and canvas[1] % height == 0,
    }


def handle_fill(args: JsonDict) -> JsonDict:
    """Fill the selection (or the whole layer) with a color or a pattern; "transparent" erases.

    Without layer_id the fill goes on a new layer on top (like draw_shape). Erasing
    needs layer_id: a new layer is empty already. One undo step; the user's colors kept.
    """
    color, pattern_name = args.get("color"), args.get("pattern")
    if (color is None) == (pattern_name is None):
        raise CommandError(
            "InvalidArgument",
            "give either 'color' or 'pattern' (one of them)",
            'e.g. {"color": "#ff8800"} or {"pattern": "Bricks"}',
        )
    pattern = find_pattern(pattern_name) if pattern_name is not None else None
    if pattern is None and (not isinstance(color, str) or not is_allowed_color(color)):
        raise CommandError(
            "InvalidArgument",
            f"'color' must be a hex color or 'transparent', not {color!r}",
            'e.g. {"color": "#ff8800"}',
        )
    image, layer, name = paint_target(args, default_name="fill")
    if color == "transparent" and layer is None:
        raise CommandError(
            "InvalidArgument",
            "erasing ('transparent') needs a 'layer_id': a new layer is empty already",
            "Give the id of the layer to cut the hole in (see get_image_state).",
        )
    pattern_info: JsonDict = {}
    with one_undo_step(image):
        if layer is None:
            layer = new_layer(image, name)
        if pattern is not None:
            pattern_info = fill_with_pattern(layer, pattern)
        elif color == "transparent":
            if not layer.has_alpha():  # without alpha, clearing paints the background color
                layer.add_alpha()
            layer.edit_clear()
        elif isinstance(color, str):  # always, after the check above; tells Pyright the type
            with user_context_kept():
                use_paint_color(color)
                layer.edit_fill(Gimp.FillType.FOREGROUND)
    # selection None: the whole layer
    return {**changed_layer(layer), **pattern_info, "selection": selection_box(image)}


GRADIENT_SHAPES = {shape.value_nick: shape for shape in Gimp.GradientType}
MAX_GRADIENT_COLORS = 16


def read_gradient_colors(args: JsonDict) -> list[str]:
    """args["colors"]: 2 to MAX_GRADIENT_COLORS hex colors, spread evenly."""
    colors = args.get("colors")
    if (
        not isinstance(colors, list)
        or not 2 <= len(colors) <= MAX_GRADIENT_COLORS
        or not all(is_hex_color(color) for color in colors)
    ):
        raise CommandError(
            "InvalidArgument",
            f"'colors' must be a list of 2 to {MAX_GRADIENT_COLORS} hex colors",
            'e.g. {"colors": ["#87ceeb", "#ffffff"]}',
        )
    return colors


def read_gradient_line(args: JsonDict, image: Gimp.Image) -> tuple[list[float], list[float]]:
    """Start and end points (image pixels); both left out = top edge to bottom edge."""
    start, end = args.get("start"), args.get("end")
    if start is None and end is None:
        return [0.0, 0.0], [0.0, float(image.get_height())]
    if not (is_point(start) and is_point(end)):
        raise CommandError(
            "InvalidArgument",
            "give both 'start' and 'end' as [x, y], or neither (top to bottom)",
            'e.g. {"start": [0, 0], "end": [512, 0]} for left to right',
        )
    return [float(v) for v in start], [float(v) for v in end]


@contextlib.contextmanager
def temporary_gradient(colors: list[str]) -> Generator[Gimp.Gradient]:
    """A GIMP gradient through these colors (evenly spaced), deleted afterwards."""
    gradient = Gimp.Gradient.new("gimp-mcp temporary")
    try:
        segments = len(colors) - 1
        if segments > 1:
            gradient.segment_range_split_uniform(0, 0, segments)
        for index in range(segments):
            gradient.segment_set_left_color(index, Gegl.Color.new(colors[index]))
            gradient.segment_set_right_color(index, Gegl.Color.new(colors[index + 1]))
        yield gradient
    finally:
        gradient.delete()  # a new gradient is a saved resource: don't leave it behind


def handle_draw_gradient(args: JsonDict) -> JsonDict:
    """Paint a gradient through the colors, on a new layer (or layer_id), inside the selection.

    The colors' own alpha is kept (gradients honor it, unlike fills). One undo step.
    """
    colors = read_gradient_colors(args)
    shape = require_choice(args.get("shape", "linear"), "shape", tuple(GRADIENT_SHAPES))
    image, layer, name = paint_target(args, default_name="gradient")
    start, end = read_gradient_line(args, image)
    with one_undo_step(image):
        if layer is None:
            layer = new_layer(image, name)
        _, offset_x, offset_y = layer.get_offsets()  # the fill takes layer coordinates
        with user_context_kept(), temporary_gradient(colors) as gradient:
            plain_paint(opacity=100.0)
            Gimp.context_set_gradient(gradient)
            layer.edit_gradient_fill(
                GRADIENT_SHAPES[shape],
                0.0,  # offset
                False,  # supersample
                1,  # supersample max depth
                0.0,  # supersample threshold
                False,  # dither
                start[0] - offset_x,
                start[1] - offset_y,
                end[0] - offset_x,
                end[1] - offset_y,
            )
    return {
        **changed_layer(layer),
        "shape": shape,
        "start": start,
        "end": end,
        "selection": selection_box(image),  # None: the whole layer
    }


# ---------------------------------------------------------------- layers

LAYER_MODES = (
    "normal",
    "multiply",
    "screen",
    "overlay",
    "softlight",
    "hardlight",
    "difference",
    "addition",
    "subtract",
    "darken-only",
    "lighten-only",
    "dodge",
    "burn",
    "hsv-hue",
    "hsv-saturation",
    "hsl-color",
    "hsv-value",
)
MODE_BY_NAME = {mode.value_nick: mode for mode in Gimp.LayerMode if mode.value_nick in LAYER_MODES}


def siblings(layer: Gimp.Layer) -> list[Gimp.Layer]:
    """The layers next to this one (its group's, or the image's top level), top first."""
    parent = layer.get_parent()
    return parent.get_children() if parent else layer.get_image().get_layers()


def layer_details(layer: Gimp.Layer) -> JsonDict:
    """changed_layer plus the properties update_layer can change."""
    image = layer.get_image()
    return {
        **changed_layer(layer),
        "opacity": round(layer.get_opacity(), 1),
        "visible": layer.get_visible(),
        "mode": layer.get_mode().value_nick,
        "position": image.get_item_position(layer),  # 0 = top of its group or the image
    }


def handle_add_layer(args: JsonDict) -> JsonDict:
    """A new canvas-sized layer: empty, or filled with fill_color; on top or above_layer_id."""
    name = read_name(args) or "Layer"
    fill = args.get("fill_color")
    if fill is not None and not is_hex_color(fill):
        raise CommandError(
            "InvalidArgument",
            f"'fill_color' must be a hex color, not {fill!r}",
            'e.g. {"fill_color": "#ffffff"}; leave it out for an empty layer',
        )
    above = args.get("above_layer_id")
    if above is None:
        image, parent, position = find_image(args), None, 0
    else:
        reference = find_layer(above)
        image = reference.get_image()
        parent, position = reference.get_parent(), image.get_item_position(reference)
    with one_undo_step(image):
        layer = new_layer(image, name, parent, position)
        if fill is not None:
            with user_context_kept(), selection_kept(image):
                Gimp.Selection.none(image)  # the whole new layer, not the user's selection
                use_paint_color(fill)
                layer.edit_fill(Gimp.FillType.FOREGROUND)
    return layer_details(layer)


def read_layer_changes(args: JsonDict, layer: Gimp.Layer) -> JsonDict:
    """The changes update_layer was given, all checked before anything changes."""
    changes: JsonDict = {}
    if (name := read_name(args)) is not None:
        changes["name"] = name
    opacity = args.get("opacity")
    if opacity is not None:
        if (
            not isinstance(opacity, int | float)
            or isinstance(opacity, bool)
            or not 0 <= opacity <= 100
        ):
            raise CommandError(
                "InvalidArgument",
                "'opacity' must be a number from 0 to 100",
                'e.g. {"opacity": 50}',
            )
        changes["opacity"] = float(opacity)
    visible = args.get("visible")
    if visible is not None:
        if not isinstance(visible, bool):
            raise CommandError(
                "InvalidArgument", "'visible' must be true or false", 'e.g. {"visible": false}'
            )
        changes["visible"] = visible
    if args.get("mode") is not None:
        changes["mode"] = require_choice(args.get("mode"), "mode", LAYER_MODES)
    for key in ("x", "y"):
        if args.get(key) is not None:
            changes[key] = require_int(args.get(key), key, example=10)
    position = args.get("position")
    if position is not None:
        last = len(siblings(layer)) - 1
        if require_int(position, "position", example=0) not in range(last + 1):
            raise CommandError(
                "InvalidArgument",
                f"'position' must be from 0 (top) to {last} (bottom) for this layer",
                "Positions count within the layer's group, or the image's top level.",
            )
        changes["position"] = position
    changes.update(read_vector_style(args, layer))
    if not changes:
        raise CommandError(
            "InvalidArgument",
            "nothing to change",
            "Give at least one of name, opacity, visible, mode, x, y, position "
            "(vector shapes also: fill_color, stroke_color, stroke_width).",
        )
    return changes


VECTOR_STYLE_KEYS = ("fill_color", "stroke_color", "stroke_width")


def read_vector_style(args: JsonDict, layer: Gimp.Layer) -> JsonDict:
    """update_layer's vector-shape changes (fill/outline color, outline width), checked."""
    style: JsonDict = {}
    for key in ("fill_color", "stroke_color"):
        color = args.get(key)
        if color is None:
            continue
        if not is_hex_color(color) or is_see_through(color):
            raise CommandError(
                "InvalidArgument",
                f"'{key}' must be a solid hex color like '#ff6600', not {color!r}",
                "Vector shapes take solid colors; fade the whole layer with opacity.",
            )
        style[key] = color
    if args.get("stroke_width") is not None:
        width = require_int(args.get("stroke_width"), "stroke_width", example=4)
        if not 1 <= width <= MAX_STROKE_WIDTH:
            raise CommandError(
                "InvalidArgument",
                f"'stroke_width' must be from 1 to {MAX_STROKE_WIDTH} pixels, not {width}",
                'e.g. {"stroke_width": 4}',
            )
        style["stroke_width"] = width
    if style and not is_vector_shape(layer):
        raise CommandError(
            "InvalidArgument",
            f"layer {layer.get_id()} is not an editable vector shape, so it has no "
            f"{', '.join(style)}",
            "Only shapes drawn with draw_shape(vector=true) can be recolored this way "
            '(get_image_state marks them "vector": true). For pixels use fill or adjust_colors.',
        )
    return style


def handle_update_layer(args: JsonDict) -> JsonDict:
    """Change a layer's name, opacity, visibility, blend mode, position (x, y) or stack order."""
    layer = find_layer(args.get("layer_id"))
    changes = read_layer_changes(args, layer)
    image = layer.get_image()
    with one_undo_step(image):
        if "name" in changes:
            layer.set_name(changes["name"])
        if "opacity" in changes:
            layer.set_opacity(changes["opacity"])
        if "visible" in changes:
            layer.set_visible(changes["visible"])
        if "mode" in changes:
            layer.set_mode(MODE_BY_NAME[changes["mode"]])
        if "x" in changes or "y" in changes:
            _, x, y = layer.get_offsets()
            layer.set_offsets(changes.get("x", x), changes.get("y", y))
        if "position" in changes:
            image.reorder_item(layer, layer.get_parent(), changes["position"])
        if any(key in changes for key in VECTOR_STYLE_KEYS):
            set_vector_style(
                layer,
                fill=changes.get("fill_color"),
                stroke=changes.get("stroke_color"),
                width=changes.get("stroke_width"),
            )
    return layer_details(layer)


def handle_delete_layer(args: JsonDict) -> JsonDict:
    """Remove a layer (a group with everything in it); never the image's only layer."""
    layer = find_layer(args.get("layer_id"))
    image = layer.get_image()
    top_level = image.get_layers()
    if len(top_level) == 1 and top_level[0].get_id() == layer.get_id():
        raise CommandError(
            "InvalidArgument",
            f"layer {layer.get_id()} is the image's only layer",
            "An image needs at least one layer: add another layer first.",
        )
    with one_undo_step(image):
        image.remove_layer(layer)
    return {
        "image_id": image.get_id(),
        "deleted_layer_id": args["layer_id"],
        "layer_count": len(image.get_layers()),
    }


def handle_duplicate_layer(args: JsonDict) -> JsonDict:
    """Copy a layer; the copy goes right above the original (GIMP names it "<name> copy")."""
    layer = find_layer(args.get("layer_id"))
    name = read_name(args)
    image = layer.get_image()
    with one_undo_step(image):
        copy = layer.copy()
        image.insert_layer(copy, layer.get_parent(), image.get_item_position(layer))
        if name is not None:
            copy.set_name(name)
    return layer_details(copy)


def handle_merge_down(args: JsonDict) -> JsonDict:
    """Merge a layer into the visible layer below it; the result grows to fit both."""
    layer = find_layer(args.get("layer_id"))
    image = layer.get_image()
    if siblings(layer)[-1].get_id() == layer.get_id():
        raise CommandError(
            "InvalidArgument",
            f"layer {layer.get_id()} is the bottom layer of its group or image",
            "There's nothing below it to merge into.",
        )
    with one_undo_step(image):
        # Returns None with no error when there's nothing visible to merge into (verified).
        merged = image.merge_down(layer, Gimp.MergeType.EXPAND_AS_NECESSARY)
    if merged is None:
        raise CommandError(
            "MergeFailed",
            f"GIMP couldn't merge layer {layer.get_id()} down",
            "The layer below must be visible: update_layer(visible=true) on it first.",
        )
    return layer_details(merged)


# ---------------------------------------------------------------- colors and filters


def read_number(args: JsonDict, name: str, low: float, high: float) -> float | None:
    """args[name] as a float in low..high, or None if it wasn't given."""
    value = args.get(name)
    if value is None:
        return None
    if not isinstance(value, int | float) or isinstance(value, bool) or not low <= value <= high:
        raise CommandError(
            "InvalidArgument",
            f"'{name}' must be a number from {low:g} to {high:g}",
            f'e.g. {{"{name}": {high / 4:g}}}',
        )
    return float(value)


def read_flag(args: JsonDict, name: str, default: bool = False) -> bool:
    """args[name] as true/false; left out = `default`."""
    value = args.get(name, default)
    if not isinstance(value, bool):
        raise CommandError(
            "InvalidArgument", f"'{name}' must be true or false", f'e.g. {{"{name}": true}}'
        )
    return value


def read_curve(args: JsonDict) -> list[tuple[float, float]] | None:
    """args["curve"]: 2+ [input, output] points from 0 to 100, as (x, y) pairs from 0 to 1."""
    curve = args.get("curve")
    if curve is None:
        return None
    if (
        not isinstance(curve, list)
        or len(curve) < 2
        or not all(is_point(point) and all(0 <= v <= 100 for v in point) for point in curve)
    ):
        raise CommandError(
            "InvalidArgument",
            "'curve' must be 2 or more [input, output] points from 0 to 100",
            'e.g. {"curve": [[0, 0], [50, 65], [100, 100]]} brightens the midtones',
        )
    return [(point[0] / 100, point[1] / 100) for point in curve]


# adjust_colors' numbers: (lowest, highest), on the -100..100 scale unless noted (server: same)
ADJUST_RANGES = {
    "brightness": (-100, 100),
    "contrast": (-100, 100),
    "hue": (-180, 180),  # degrees
    "saturation": (-100, 100),
    "lightness": (-100, 100),
    "black_point": (0, 100),  # % of the input range
    "white_point": (0, 100),
    "midtones": (-100, 100),
    "shadows": (-100, 100),
    "highlights": (-100, 100),
    "cyan_red": (-100, 100),
    "magenta_green": (-100, 100),
    "yellow_blue": (-100, 100),
    "colorize_hue": (0, 360),  # degrees
    "colorize_saturation": (0, 100),
    "threshold": (0, 100),
}
POSTERIZE_LEVELS = (2, 255)  # fewest and most levels (server: same)


def read_adjustments(args: JsonDict) -> JsonDict:
    """Every adjustment given, checked (ranges in ADJUST_RANGES)."""
    given: JsonDict = {}
    for name, (low, high) in ADJUST_RANGES.items():
        if (value := read_number(args, name, low, high)) is not None:
            given[name] = value
    posterize = args.get("posterize")
    if posterize is not None:
        fewest, most = POSTERIZE_LEVELS
        if not fewest <= require_int(posterize, "posterize", example=4) <= most:
            raise CommandError(
                "InvalidArgument",
                f"'posterize' must be from {fewest} to {most} levels",
                'e.g. {"posterize": 4}',
            )
        given["posterize"] = posterize
    if (curve := read_curve(args)) is not None:
        given["curve"] = curve
    for flag in ("auto_stretch", "equalize", "desaturate", "invert"):
        if read_flag(args, flag):
            given[flag] = True
    if "colorize_saturation" in given and "colorize_hue" not in given:
        raise CommandError(
            "InvalidArgument",
            "'colorize_saturation' needs 'colorize_hue'",
            'e.g. {"colorize_hue": 30, "colorize_saturation": 60} for a warm sepia tint',
        )
    if not given:
        raise CommandError(
            "InvalidArgument", "nothing to adjust", "Give at least one adjustment, e.g. brightness."
        )
    return given


def merge_gimp_filter(layer: Gimp.Layer, operation: str, settings: JsonDict) -> None:
    """Run one filter ("gegl:..." or GIMP's own "gimp:...") on the layer, baked in.

    Follows the selection; no filter stays on the layer (verified). The settings must
    already be what the filter takes (checked numbers, enum values, Gegl.Color...).
    """
    drawable_filter = Gimp.DrawableFilter.new(layer, operation, operation)
    config = drawable_filter.get_config()
    for key, value in settings.items():
        config.set_property(key, value)
    layer.merge_filter(drawable_filter)


def wrapped_filter(layer: Gimp.Layer, operation: str, settings: JsonDict) -> None:
    """Run a GEGL filter as if the layer repeated, so its edges wrap around (for textures).

    The 3x3 tile trick: the layer repeated (gegl:tile), cut to 3 x 3 copies (the
    layer with one copy on every side), the filter, then the middle copy cut out
    and written to the layer's shadow buffer; merge_shadow applies it inside the
    selection, like GIMP's own filters. The cut to 3 x 3 matters: on an endless
    input, blur and others silently change nothing (verified; guard in
    tests/test_gimp_traps.py). GEGL only computes what the middle needs.
    """
    w, h = layer.get_width(), layer.get_height()
    graph = Gegl.Node()
    source = graph.create_child("gegl:buffer-source")
    source.set_property("buffer", layer.get_buffer())
    repeat = graph.create_child("gegl:tile")
    sheet = graph.create_child("gegl:crop")  # 3 x 3 copies: finite, so every filter works
    for key, number in (("x", -w), ("y", -h), ("width", 3 * w), ("height", 3 * h)):
        sheet.set_property(key, float(number))
    work = graph.create_child(operation)
    for key, value in settings.items():
        work.set_property(key, value)  # same values as DrawableFilter (choice names too)
    middle = graph.create_child("gegl:crop")
    for key, number in (("x", 0), ("y", 0), ("width", w), ("height", h)):
        middle.set_property(key, float(number))
    source.link(repeat)
    repeat.link(sheet)
    sheet.link(work)
    work.link(middle)
    write_to_shadow(layer, graph, middle)


def write_to_shadow(layer: Gimp.Layer, graph: Gegl.Node, last: Gegl.Node) -> None:
    """Send a GEGL graph's result into the layer, the way GIMP's own C plug-ins do.

    It goes to the layer's shadow buffer; merge_shadow then applies it inside the
    selection as one undoable change (verified).
    """
    shadow = layer.get_shadow_buffer()
    sink = graph.create_child("gegl:write-buffer")
    sink.set_property("buffer", shadow)
    last.link(sink)
    sink.process()
    shadow.flush()
    layer.merge_shadow(True)  # True = undoable
    layer.update(0, 0, layer.get_width(), layer.get_height())


def smooth_curve(points: list[tuple[float, float]]) -> Gimp.Curve:
    """A Gimp.Curve through (x, y) points from 0 to 1, for the "gimp:curves" filter."""
    curve = Gimp.Curve.new()  # starts with no points
    for x, y in points:
        curve.add_point(x, y)
    return curve


def hue_color(hue: float, saturation: float) -> Gegl.Color:
    """The color "gimp:colorize" tints with: hue in degrees, saturation 0-100."""
    color = Gegl.Color.new("#000000")
    color.set_hsla(hue / 360, saturation / 100, 0.5, 1.0)  # lightness 0.5 = no change
    return color


def apply_adjustments(layer: Gimp.Layer, given: JsonDict) -> None:
    """Apply the adjustments in a fixed order: corrections first, then looks, then effects.

    Through GIMP's own color filters: the matching Drawable methods (levels,
    brightness_contrast, ...) are deprecated in GIMP 3.2. Each filter below gives the
    same pixels as the method it replaces (verified); note their scales: amounts are
    -1..1, hue -1..1 (= -180..180 degrees), levels and threshold 0..1.
    """
    value = Gimp.HistogramChannel.VALUE
    if given.get("auto_stretch"):
        layer.levels_stretch()
    if given.get("equalize"):
        layer.equalize(False)
    if given.keys() & {"black_point", "white_point", "midtones"}:
        merge_gimp_filter(
            layer,
            "gimp:levels",
            {
                "trc": Gimp.TRCType.LINEAR,  # what the old levels() used
                "channel": value,
                "low-input": given.get("black_point", 0) / 100,
                "high-input": given.get("white_point", 100) / 100,
                "clamp-input": True,
                "gamma": 10 ** (given.get("midtones", 0) / 100),  # 0.1..10; >1 brightens
                "low-output": 0.0,
                "high-output": 1.0,
                "clamp-output": True,
            },
        )
    if "curve" in given:
        merge_gimp_filter(
            layer,
            "gimp:curves",
            {
                "channel": value,
                "trc": Gimp.TRCType.NON_LINEAR,  # what the old curves_spline() used
                "curve": smooth_curve(given["curve"]),
            },
        )
    if given.keys() & {"brightness", "contrast"}:
        merge_gimp_filter(
            layer,
            "gimp:brightness-contrast",
            {
                "brightness": given.get("brightness", 0) / 100,
                "contrast": given.get("contrast", 0) / 100,
            },
        )
    if given.keys() & {"shadows", "highlights"}:
        # GIMP's defaults for the rest: white point 0, radius 100, compress 50, color 100/50
        merge_gimp_filter(
            layer,
            "gegl:shadows-highlights",
            {
                "shadows": float(given.get("shadows", 0)),
                "highlights": float(given.get("highlights", 0)),
            },
        )
    if given.keys() & {"hue", "saturation", "lightness"}:
        merge_gimp_filter(
            layer,
            "gimp:hue-saturation",
            {
                "range": Gimp.HueRange.ALL,
                "hue": given.get("hue", 0) / 180,
                "saturation": given.get("saturation", 0) / 100,
                "lightness": given.get("lightness", 0) / 100,
            },
        )
    if given.keys() & {"cyan_red", "magenta_green", "yellow_blue"}:
        merge_gimp_filter(
            layer,
            "gimp:color-balance",
            {
                "range": Gimp.TransferMode.MIDTONES,
                "preserve-luminosity": True,  # keep the brightness
                "cyan-red": given.get("cyan_red", 0) / 100,
                "magenta-green": given.get("magenta_green", 0) / 100,
                "yellow-blue": given.get("yellow_blue", 0) / 100,
            },
        )
    if "colorize_hue" in given:
        # The filter tints with its "color" setting; its hue/saturation settings alone
        # don't match the old colorize_hsl (verified).
        tint = hue_color(given["colorize_hue"], given.get("colorize_saturation", 50.0))
        merge_gimp_filter(layer, "gimp:colorize", {"color": tint})
    if given.get("desaturate"):
        merge_gimp_filter(layer, "gimp:desaturate", {"mode": Gimp.DesaturateMode.LUMINANCE})
    if given.get("invert"):
        merge_gimp_filter(layer, "gegl:invert-gamma", {})  # = the old invert(linear=False)
    if "posterize" in given:
        merge_gimp_filter(layer, "gimp:posterize", {"levels": given["posterize"]})
    if "threshold" in given:
        merge_gimp_filter(
            layer,
            "gimp:threshold",
            {"channel": value, "low": given["threshold"] / 100, "high": 1.0},
        )


def paintable_layer(layer_id: object) -> Gimp.Layer:
    """The layer with this id, refusing groups (they have no pixels of their own)."""
    layer = find_layer(layer_id)
    if layer.is_group():
        raise CommandError(
            "InvalidArgument",
            f"layer {layer.get_id()} is a layer group, which has no pixels to change",
            "Use the id of one of its layers (see get_image_state).",
        )
    return layer


def handle_adjust_colors(args: JsonDict) -> JsonDict:
    """Adjust one layer's colors (inside the selection, if any); several at once, one undo step."""
    layer = paintable_layer(args.get("layer_id"))
    given = read_adjustments(args)
    image = layer.get_image()
    with one_undo_step(image):
        apply_adjustments(layer, given)
    return {
        **changed_layer(layer),
        "applied": list(given),  # the adjustments' names
        "selection": selection_box(image),
    }


# The GEGL filters apply_filter offers (owner's four groups; the server's Filter list must
# match, guard in tests/test_adjust.py). Names without the "gegl:" prefix.
FILTERS = (
    "gaussian-blur",
    "motion-blur-linear",
    "motion-blur-zoom",
    "unsharp-mask",
    "pixelize",
    "noise-rgb",
    "noise-spread",
    "emboss",
    "edge-sobel",
    "ripple",
    "waves",
    "whirl-pinch",
    "lens-distortion",
    "cartoon",
    "oilify",
    "mosaic",
    "dropshadow",
    "vignette",
    "softglow",
)
# Filters that work around the image's center: on a repeating layer there is no center,
# so wrap_edges refuses them (wrapped, they'd give a different, 3x larger effect).
CENTERED_FILTERS = ("motion-blur-zoom", "waves", "whirl-pinch", "lens-distortion", "vignette")
NUMBER_TYPES = ("gdouble", "gfloat")
INTEGER_TYPES = ("gint", "guint", "gint64", "guint64")
NO_LIMIT = 1e300  # GEGL uses the largest double for "no limit"


def setting_kind(spec: GObject.ParamSpec) -> str | None:
    """What a GEGL setting takes: number, integer, boolean, choice or color (None: not offered)."""
    type_name = spec.value_type.name
    if type_name in NUMBER_TYPES:
        return "number"
    if type_name in INTEGER_TYPES:
        return "integer"
    if type_name == "gboolean":
        return "boolean"
    if type_name == "GeglColor":
        return "color"
    if spec.value_type.is_a(GObject.TYPE_ENUM):
        return "choice"
    return None  # strings, paths, buffers: nothing a model should set


def enum_type(spec: GObject.ParamSpec) -> Any:  # noqa: ANN401  (stubs: enums don't iterate)
    """The Python enum of a choice setting, e.g. Gimp.ImageType.

    GIMP's and GEGL's own enums come from their type library: building them from
    spec.enum_class, done for the hundreds of procedure arguments, crashed the plug-in.
    GEGL filters' enums (like GeglRippleWaveType) aren't in a library: spec.enum_class.
    """
    type_name = spec.value_type.name
    for prefix, library in (("Gimp", Gimp), ("Gegl", Gegl)):
        if type_name.startswith(prefix):
            found = getattr(library, type_name.removeprefix(prefix), None)
            if found is not None:
                return found
    return spec.enum_class


def choice_names(spec: GObject.ParamSpec) -> list[str]:
    """The names a choice setting takes, e.g. ["sine", "triangle"]."""
    return [value.value_nick for value in enum_type(spec)]


def filter_settings(filter_name: str) -> dict[str, GObject.ParamSpec]:
    """The settings a model may give for this filter, by name (read live from GEGL)."""
    return {
        spec.name: spec
        for spec in Gegl.Operation.list_properties(f"gegl:{filter_name}")
        if setting_kind(spec) is not None
    }


def describe_setting(spec: GObject.ParamSpec) -> JsonDict:
    """One setting as JSON: name, what it does, kind, default, range or choices."""
    kind = setting_kind(spec)
    info: JsonDict = {
        "name": spec.name,
        "description": spec.get_blurb() or spec.get_nick() or "",  # some have no blurb
        "kind": kind,
    }
    if kind == "choice":
        info["choices"] = choice_names(spec)
        info["default"] = enum_type(spec)(spec.default_value).value_nick
    elif kind == "color":
        info["default"] = color_to_hex(spec.get_default_value())
    else:
        info["default"] = spec.default_value
    if kind in ("number", "integer"):
        info["min"] = spec.minimum if abs(spec.minimum) < NO_LIMIT else None
        info["max"] = spec.maximum if abs(spec.maximum) < NO_LIMIT else None
    return info


def handle_describe_filter(args: JsonDict) -> JsonDict:
    """The settings of one filter or generator, by their real names. Changes nothing."""
    name = require_choice(args.get("filter"), "filter", FILTERS + GENERATORS)
    return {
        "filter": name,
        "settings": [describe_setting(spec) for spec in filter_settings(name).values()],
    }


def setting_value(spec: GObject.ParamSpec, value: object) -> object:
    """A model's value for this setting, checked and turned into what GEGL takes."""
    kind = setting_kind(spec)
    hint = f"describe_filter lists '{spec.name}' with its range or choices"
    if kind == "choice":
        choices = choice_names(spec)
        if value not in choices:
            raise CommandError(
                "InvalidArgument", f"'{spec.name}' must be one of {', '.join(choices)}", hint
            )
        return value  # GEGL takes a choice by its name (verified)
    if kind == "color":
        if not is_hex_color(value):
            raise CommandError("InvalidArgument", f"'{spec.name}' must be a hex color", hint)
        return Gegl.Color.new(value)
    if kind == "boolean":
        if not isinstance(value, bool):
            raise CommandError("InvalidArgument", f"'{spec.name}' must be true or false", hint)
        return value
    whole = kind == "integer"
    if (
        isinstance(value, bool)
        or not isinstance(value, int if whole else int | float)
        or not spec.minimum <= value <= spec.maximum
    ):
        low = f"{spec.minimum:g}" if abs(spec.minimum) < NO_LIMIT else "any"
        high = f"{spec.maximum:g}" if abs(spec.maximum) < NO_LIMIT else "any"
        raise CommandError(
            "InvalidArgument",
            f"'{spec.name}' must be {'a whole number' if whole else 'a number'} from {low} to {high}",
            hint,
        )
    return value if whole else float(value)


def read_filter_settings(args: JsonDict, name: str) -> JsonDict:
    """args["settings"] checked against the filter's real settings (all before any change)."""
    settings = args.get("settings") or {}
    if not isinstance(settings, dict):
        raise CommandError(
            "InvalidArgument",
            "'settings' must be an object",
            'e.g. {"settings": {"amplitude": 10}}',
        )
    specs = filter_settings(name)
    unknown = sorted(set(settings) - specs.keys())
    if unknown:
        raise CommandError(
            "InvalidArgument",
            f"{name} has no setting {', '.join(map(repr, unknown))}",
            f"Its settings: {', '.join(specs)} (describe_filter explains them).",
        )
    return {key: setting_value(specs[key], value) for key, value in settings.items()}


def handle_apply_filter(args: JsonDict) -> JsonDict:
    """Apply a GEGL filter to one layer (inside the selection), baked into its pixels.

    wrap_edges: the filter sees the layer as repeating (wrapped_filter), so a texture
    stays seamless; centered filters are refused and the layer must cover the canvas.
    """
    layer = paintable_layer(args.get("layer_id"))
    name = require_choice(args.get("filter"), "filter", FILTERS)
    settings = read_filter_settings(args, name)
    wrap = read_flag(args, "wrap_edges")
    if wrap:
        if name in CENTERED_FILTERS:
            raise CommandError(
                "InvalidArgument",
                f"{name} works around the image's center, so it can't wrap at the edges",
                "Leave out wrap_edges for this filter.",
            )
        require_canvas_sized(layer)
    image = layer.get_image()
    with one_undo_step(image):
        if wrap:
            wrapped_filter(layer, f"gegl:{name}", settings)
        else:
            merge_gimp_filter(layer, f"gegl:{name}", settings)
    return {
        **changed_layer(layer),
        "filter": name,
        "settings": args.get("settings") or {},
        "wrap_edges": wrap,
        "selection": selection_box(image),
    }


# ---------------------------------------------------------------- textures


def require_canvas_sized(layer: Gimp.Layer) -> None:
    """Refuse a layer that isn't exactly canvas-sized at 0,0.

    A texture repeats at the canvas edges, so working at a smaller or moved layer's
    edges would leave seams in the exported file.
    """
    image = layer.get_image()
    _, x, y = layer.get_offsets()
    size = (layer.get_width(), layer.get_height())
    if (x, y) != (0, 0) or size != (image.get_width(), image.get_height()):
        raise CommandError(
            "InvalidArgument",
            f"layer {layer.get_id()} is {size[0]}x{size[1]} at {x},{y}, but the canvas is "
            f"{image.get_width()}x{image.get_height()}: a texture repeats at the canvas edges",
            "Make the layer cover the canvas first: transform_layer (scale or crop) and "
            "update_layer x=0, y=0.",
        )


def handle_make_seamless(args: JsonDict) -> JsonDict:
    """Blend a layer's edges so it repeats without seams (GIMP's Filters > Map > Tile Seamless).

    The whole layer, whatever is selected: blending only part of a texture's edges
    leaves a seam (verified). The user's selection comes back afterwards. The layer
    must cover the canvas exactly, because an exported texture repeats at the canvas
    edges. One undo step.
    """
    layer = paintable_layer(args.get("layer_id"))
    require_canvas_sized(layer)
    image = layer.get_image()
    with one_undo_step(image), selection_kept(image):
        Gimp.Selection.none(image)  # the whole layer, not just the selected part
        merge_gimp_filter(layer, "gegl:tile-seamless", {})
    return changed_layer(layer)


# GEGL's generators that generate_texture offers (names without "gegl:"; the server's
# Generator list must match, guard in tests/test_texture.py). They paint over the layer.
GENERATORS = (
    "noise-solid",
    "perlin-noise",
    "simplex-noise",
    "cell-noise",
    "plasma",
    "sinus",
    "checkerboard",
    "grid",
    "maze",
)
# How each one repeats without seams (verified, GIMP_API.md "Generators"):
NATIVE_TILING = {"noise-solid": "tileable", "sinus": "tiling", "maze": "tileable"}  # own setting
BLENDED_TILING = ("perlin-noise", "simplex-noise", "cell-noise", "plasma")  # Tile Seamless after
CELL_TILING = {"checkerboard": 2, "grid": 1, "maze": 1}  # repeat if this many cells divide the size
# Set by the bridge, never by the model: the layer's size (plasma and sinus otherwise render
# only 1024x768, noise-solid tiles at the wrong size) and the tiling switches (seamless decides).
AUTOMATIC_SETTINGS = ("width", "height", "tileable", "tiling")


def generator_settings(args: JsonDict, name: str, layer: Gimp.Layer, seamless: bool) -> JsonDict:
    """The model's settings for this generator, plus the ones the bridge sets itself."""
    automatic = sorted(set(args.get("settings") or {}) & set(AUTOMATIC_SETTINGS))
    if automatic:
        raise CommandError(
            "InvalidArgument",
            f"{', '.join(map(repr, automatic))} is set automatically",
            "Leave it out: the size is the layer's, and seamless=true/false decides tiling.",
        )
    settings = read_filter_settings(args, name)
    specs = Gegl.Operation.list_properties(f"gegl:{name}")
    if any(spec.name == "width" for spec in specs):
        settings["width"], settings["height"] = layer.get_width(), layer.get_height()
    if name in NATIVE_TILING:
        settings[NATIVE_TILING[name]] = seamless
    return settings


def repeats_evenly(layer: Gimp.Layer, name: str, settings: JsonDict, seamless: bool) -> bool:
    """Whether the generated layer repeats without seams (cell patterns: if the cells fit)."""
    if name not in CELL_TILING:
        return seamless
    specs = filter_settings(name)
    period_x = settings.get("x", specs["x"].default_value) * CELL_TILING[name]
    period_y = settings.get("y", specs["y"].default_value) * CELL_TILING[name]
    fits = layer.get_width() % period_x == 0 and layer.get_height() % period_y == 0
    return fits and (seamless or name not in NATIVE_TILING)


def map_to_colors(layer: Gimp.Layer, colors: list[str]) -> None:
    """Recolor by brightness: black becomes the first color, white the last.

    GIMP's own Colors > Map > Gradient Map (plug-in-gradmap) with a temporary
    gradient through the colors; it follows the selection (verified).
    """
    procedure = Gimp.get_pdb().lookup_procedure("plug-in-gradmap")
    with user_context_kept(), temporary_gradient(colors) as gradient:
        Gimp.context_set_gradient(gradient)
        config = procedure.create_config()
        config.set_property("run-mode", Gimp.RunMode.NONINTERACTIVE)
        config.set_property("image", layer.get_image())
        config.set_core_object_array("drawables", [layer])  # a list needs this setter
        status = procedure.run(config).index(0)
    if status != Gimp.PDBStatusType.SUCCESS:
        raise CommandError(
            "FilterFailed",
            f"GIMP's Gradient Map failed ({status.value_nick})",
            "Try again without colors, or call get_image_state to check the layer.",
        )


def handle_generate_texture(args: JsonDict) -> JsonDict:
    """Paint a generated texture (noise, cells, plasma, checkerboard...) over a layer.

    seamless (default true) makes it repeat without seams: the generator's own
    tiling, or GIMP's Tile Seamless after it; the whole layer then changes (the
    selection is kept), as with make_seamless. seamless=false follows the selection,
    like GIMP's Filters > Render. colors recolors it by brightness. One undo step.
    """
    name = require_choice(args.get("kind"), "kind", GENERATORS)
    seamless = read_flag(args, "seamless", default=True)
    colors = read_gradient_colors(args) if args.get("colors") is not None else None
    image, layer, layer_name = paint_target(args, default_name=name)
    if layer is not None and seamless:
        require_canvas_sized(layer)
    with one_undo_step(image), selection_kept(image):
        if layer is None:
            layer = new_layer(image, layer_name)
        settings = generator_settings(args, name, layer, seamless)
        if seamless:
            Gimp.Selection.none(image)  # the whole layer: part of a texture can't tile
        merge_gimp_filter(layer, f"gegl:{name}", settings)
        if seamless and name in BLENDED_TILING:
            merge_gimp_filter(layer, "gegl:tile-seamless", {})
        if colors is not None:
            map_to_colors(layer, colors)
    return {
        **changed_layer(layer),
        "kind": name,
        "settings": args.get("settings") or {},
        "seamless": seamless,
        "repeats_evenly": repeats_evenly(layer, name, settings, seamless),
        "colors": colors,
        "selection": None if seamless else selection_box(image),  # None: the whole layer
    }


DEFAULT_NORMAL_STRENGTH = 10.0  # gegl:normal-map's own default "scale"
STRENGTH_RANGE = (0.1, 100)  # generate_map_set's "strength" (server: same)


def map_layer(source: Gimp.Layer, name: str, above: Gimp.Layer) -> Gimp.Layer:
    """A hidden copy of `source`, right above `above`, at full strength: one map of a set."""
    image = source.get_image()
    copy = source.copy()
    image.insert_layer(copy, above.get_parent(), image.get_item_position(above))
    copy.set_name(name)
    copy.set_visible(False)  # the image keeps looking like the albedo
    copy.set_opacity(100.0)
    copy.set_mode(Gimp.LayerMode.NORMAL)
    return copy


def handle_generate_map_set(args: JsonDict) -> JsonDict:
    """Make height, normal and roughness maps from a color texture (the albedo), as layers.

    height = the albedo's brightness; normal = GIMP's Filters > Generic > Normal Map on
    it, tileable, OpenGL style (green up, what Blender expects: GEGL's default is
    DirectX, so flip-y); roughness = the brightness inverted, squeezed to 25-90%
    (dark cracks rough, bright tops smoother). The maps are hidden layers above the
    albedo (top to bottom: roughness, normal, height), made from the whole layer
    (selection kept). One undo step.
    """
    albedo = paintable_layer(args.get("layer_id"))
    require_canvas_sized(albedo)
    strength = read_number(args, "strength", *STRENGTH_RANGE)
    if strength is None:
        strength = DEFAULT_NORMAL_STRENGTH
    image = albedo.get_image()
    base = albedo.get_name()
    with one_undo_step(image), selection_kept(image):
        Gimp.Selection.none(image)  # whole maps, so they line up with the albedo
        height = map_layer(albedo, f"{base} height", above=albedo)
        merge_gimp_filter(height, "gimp:desaturate", {"mode": Gimp.DesaturateMode.LUMINANCE})
        normal = map_layer(height, f"{base} normal", above=height)
        merge_gimp_filter(
            normal, "gegl:normal-map", {"scale": strength, "flip-y": True, "tileable": True}
        )
        roughness = map_layer(height, f"{base} roughness", above=normal)
        merge_gimp_filter(roughness, "gegl:invert-gamma", {})
        merge_gimp_filter(
            roughness,
            "gimp:levels",
            {
                "trc": Gimp.TRCType.NON_LINEAR,  # as the eye sees it
                "channel": Gimp.HistogramChannel.VALUE,
                "low-input": 0.0,
                "high-input": 1.0,
                "gamma": 1.0,
                "low-output": 0.25,
                "high-output": 0.9,
            },
        )
    maps = {"albedo": albedo, "height": height, "normal": normal, "roughness": roughness}
    return {
        "image_id": image.get_id(),
        "width": image.get_width(),
        "height": image.get_height(),
        "strength": strength,
        "maps": {
            kind: {"layer_id": layer.get_id(), "layer_name": layer.get_name()}
            for kind, layer in maps.items()
        },
    }


# ---------------------------------------------------------------- shared helpers


def new_layer(
    image: Gimp.Image, name: str, parent: Gimp.Layer | None = None, position: int = 0
) -> Gimp.Layer:
    """A transparent canvas-sized layer (new layers start empty); default: the top of the image."""
    layer = Gimp.Layer.new(
        image,
        name,
        image.get_width(),
        image.get_height(),
        Gimp.ImageType.RGBA_IMAGE,
        100.0,
        Gimp.LayerMode.NORMAL,
    )
    image.insert_layer(layer, parent, position)  # position 0 = top of `parent` (None: image)
    return layer


def open_window(image: Gimp.Image) -> str:
    """Show the image in a new GIMP window; "no screen" when GIMP runs headless."""
    try:
        Gimp.Display.new(image)
    except TypeError:  # GIMP without a screen (headless) can't open windows
        return "no screen"
    return "opened"


def require_choice(value: object, name: str, choices: tuple[str, ...]) -> str:
    """Return `value` if it is one of `choices`, else raise InvalidArgument."""
    if value not in choices:
        raise CommandError(
            "InvalidArgument",
            f"'{name}' must be one of {', '.join(choices)}, not {value!r}",
            f'e.g. {{"{name}": "{choices[0]}"}}',
        )
    return str(value)


def require_path(value: object, name: str) -> Path:
    """An absolute file path, or InvalidArgument."""
    if not isinstance(value, str) or not value.strip() or not Path(value).is_absolute():
        raise CommandError(
            "InvalidArgument",
            f"'{name}' must be a full file path, not {value!r}",
            'e.g. {"' + name + '": "C:/Users/me/Pictures/photo.png"}',
        )
    return Path(value)


@contextlib.contextmanager
def one_undo_step(image: Gimp.Image) -> Generator[None]:
    """Everything inside becomes one undo step, and GIMP's windows show it after."""
    image.undo_group_start()
    try:
        yield
    finally:
        image.undo_group_end()
        Gimp.displays_flush()


# ---------------------------------------------------------------- files

# .svg = GIMP 3.2's own SVG export: vector layers become paths, text stays text,
# pixel layers are embedded as PNG pictures (verified).
EXPORT_TYPES = (".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp", ".xcf", ".svg")


def handle_open_image(args: JsonDict) -> JsonDict:
    """Open an image file in GIMP, in a new window."""
    path = require_path(args.get("path"), "path")
    if not path.is_file():  # file_load doesn't raise for a missing file (verified)
        raise CommandError(
            "InvalidArgument",
            f"no file at {path}",
            "Check the path; it must be a full path to an existing image file.",
        )
    image = Gimp.file_load(Gimp.RunMode.NONINTERACTIVE, Gio.File.new_for_path(str(path)))
    if image is None or not image.is_valid():
        raise CommandError("OpenFailed", f"GIMP could not open {path}", "Is it an image file?")
    window = open_window(image)
    Gimp.displays_flush()
    return {
        "image_id": image.get_id(),
        "name": image.get_name(),
        "width": image.get_width(),
        "height": image.get_height(),
        "layer_count": len(image.get_layers()),
        "window": window,
    }


def handle_export_image(args: JsonDict) -> JsonDict:
    """Save an image to a file; the format follows the extension (visible layers merged).

    layer_id saves only that layer, canvas-sized and as painted (even if hidden), through
    the same temporary one-layer image as a one-layer preview (e.g. one texture map).
    """
    path = require_path(args.get("path"), "path")
    if path.suffix.lower() not in EXPORT_TYPES:
        raise CommandError(
            "InvalidArgument",
            f"can't export to {path.suffix or 'a file without an extension'}",
            f"Use one of: {', '.join(EXPORT_TYPES)}.",
        )
    if not path.parent.is_dir():
        raise CommandError(
            "InvalidArgument", f"the folder {path.parent} doesn't exist", "Use an existing folder."
        )
    if path.exists() and args.get("overwrite") is not True:
        raise CommandError(
            "FileExists",
            f"{path} already exists",
            "Pick another name, or pass overwrite=true if replacing it is really wanted.",
        )
    layer_id = args.get("layer_id")
    if layer_id is not None and args.get("image_id") is not None:
        raise CommandError(
            "InvalidArgument",
            "give 'image_id' or 'layer_id', not both",
            "layer_id alone saves that layer; image_id alone saves the whole image.",
        )
    layer = find_layer(layer_id) if layer_id is not None else None
    image = layer.get_image() if layer is not None else find_image(args)
    saved = image_with_only(layer) if layer is not None else image
    try:
        if not Gimp.file_save(
            Gimp.RunMode.NONINTERACTIVE, saved, Gio.File.new_for_path(str(path)), None
        ):
            raise CommandError(
                "ExportFailed",
                f"GIMP could not write {path}",
                "Check that the folder can be written to and the file isn't open in another program.",
            )
    finally:
        if saved is not image:
            saved.delete()  # the temporary one-layer image
    result: JsonDict = {
        "image_id": image.get_id(),
        "path": str(path),
        "bytes": path.stat().st_size,
        "width": image.get_width(),
        "height": image.get_height(),
    }
    if layer is not None:
        result["layer_id"] = layer.get_id()
    return result


DEFAULT_VARIANT_SIZES = (16, 32, 48, 64, 128, 256, 512)  # px, longest side (server: same)
FAVICON_SIZES = (16, 32, 48)  # px, the usual favicon.ico sizes, one layer each
MAX_VARIANTS = 20
FILE_NAME_FORBIDDEN = set('<>:"/\\|?*')  # not allowed in Windows file names


def read_variant_sizes(args: JsonDict) -> list[int]:
    """args["sizes"] (default: the common logo set), each 1 to MAX_CANVAS_SIZE, sorted."""
    sizes = args.get("sizes", list(DEFAULT_VARIANT_SIZES))
    if not isinstance(sizes, list) or not 1 <= len(sizes) <= MAX_VARIANTS:
        raise CommandError(
            "InvalidArgument",
            f"'sizes' must be a list of 1 to {MAX_VARIANTS} sizes in pixels",
            'e.g. {"sizes": [16, 32, 64, 512]}; leave it out for the common logo set',
        )
    return sorted({require_size(size, "sizes") for size in sizes})


def read_file_name(args: JsonDict) -> str:
    """args["name"]: the start of every file name (e.g. "logo" -> logo-32.png)."""
    name = args.get("name")
    if (
        not isinstance(name, str)
        or not 0 < len(name) <= MAX_NAME_LENGTH
        or FILE_NAME_FORBIDDEN & set(name)
    ):
        raise CommandError(
            "InvalidArgument",
            f"'name' must be a plain file name start like 'logo', not {name!r}",
            "No folders or <>:\"/\\|?* in it; the folder goes in 'folder'.",
        )
    return name


def scale_vector_outlines(layers: list[Gimp.Layer], factor: float) -> None:
    """Scale every vector shape's outline width by `factor` (into groups too).

    GIMP's Scale Image scales the shapes but keeps the outline width (verified), so a
    variant would look different from the logo without this.
    """
    for layer in layers:
        if layer.is_group():
            scale_vector_outlines(layer.get_children(), factor)
        elif is_vector_shape(layer) and layer.get_enable_stroke():
            set_vector_style(layer, width=layer.get_stroke_width() * factor)


def scaled_copy(source: Gimp.Image, longest: int) -> Gimp.Image:
    """A duplicate of `source` scaled so its longest side is `longest`, shape kept.

    Uses the interpolation from GIMP's Preferences, as Image > Scale Image does.
    The caller deletes the copy.
    """
    copy = source.duplicate()
    width, height = source.get_width(), source.get_height()
    factor = longest / max(width, height)
    copy.scale(max(1, round(width * factor)), max(1, round(height * factor)))
    scale_vector_outlines(copy.get_layers(), factor)
    return copy


def add_square_icon(icon: Gimp.Image, source: Gimp.Image, size: int) -> None:
    """Add `source`, scaled to fit `size` x `size` and centered, as one layer of `icon`.

    An icon is square; a wide logo gets transparent space above and below.
    """
    image = scaled_copy(source, size)  # a whole image, so resize takes offsets
    try:
        left, top = (size - image.get_width()) // 2, (size - image.get_height()) // 2
        image.resize(size, size, left, top)
        merged = image.merge_visible_layers(Gimp.MergeType.CLIP_TO_IMAGE)
        if merged is None:  # hidden layers stay in the copy; only the merged one is used
            raise CommandError("NothingVisible", "no visible layers to export", "Show a layer.")
        if not merged.has_alpha():
            merged.add_alpha()  # without alpha the new space is a color, and the ICO gets a palette
        merged.resize_to_image_size()
        layer = Gimp.Layer.new_from_drawable(merged, icon)
        icon.insert_layer(layer, None, 0)
        layer.set_name(f"{size}px")
    finally:
        image.delete()


def favicon_image(source: Gimp.Image) -> Gimp.Image:
    """A new image with one square layer per favicon size: how GIMP's ICO export reads it."""
    icon = Gimp.Image.new(max(FAVICON_SIZES), max(FAVICON_SIZES), Gimp.ImageBaseType.RGB)
    try:
        for size in FAVICON_SIZES:
            add_square_icon(icon, source, size)
    except Exception:
        icon.delete()
        raise
    return icon


def save_file(image: Gimp.Image, path: Path) -> int:
    """Save `image` to `path` (format from the extension); return the file's size in bytes."""
    if not Gimp.file_save(
        Gimp.RunMode.NONINTERACTIVE, image, Gio.File.new_for_path(str(path)), None
    ):
        raise CommandError(
            "ExportFailed",
            f"GIMP could not write {path}",
            "Check that the folder can be written to and the file isn't open in another program.",
        )
    return path.stat().st_size


def handle_export_variants(args: JsonDict) -> JsonDict:
    """Save the image (or one layer) as PNGs at several sizes, plus favicon.ico if asked.

    Works on copies: the image itself is unchanged. Every file is checked before the
    first one is written, so a refusal never leaves half the set behind.
    """
    folder = require_path(args.get("folder"), "folder")
    if not folder.is_dir():
        raise CommandError(
            "InvalidArgument", f"the folder {folder} doesn't exist", "Use an existing folder."
        )
    name = read_file_name(args)
    sizes = read_variant_sizes(args)
    transparent, favicon = read_flag(args, "transparent"), read_flag(args, "favicon")
    layer_id = args.get("layer_id")
    if layer_id is not None and (args.get("image_id") is not None or transparent):
        raise CommandError(
            "InvalidArgument",
            "'layer_id' can't be used with 'image_id' or 'transparent'",
            "layer_id saves that layer alone (already without the others); image_id with "
            "transparent saves the image without its bottom layer.",
        )
    targets = [folder / f"{name}-{size}.png" for size in sizes]
    icon_path = folder / "favicon.ico"
    existing = [p for p in [*targets, *([icon_path] if favicon else [])] if p.exists()]
    if existing and args.get("overwrite") is not True:
        raise CommandError(
            "FileExists",
            f"{len(existing)} of the files already exist, e.g. {existing[0]}",
            "Pick another name or folder, or pass overwrite=true if replacing them is wanted.",
        )
    layer = find_layer(layer_id) if layer_id is not None else None
    image = layer.get_image() if layer is not None else find_image(args)
    base = image_with_only(layer) if layer is not None else image.duplicate()
    try:
        if transparent:
            bottom = base.get_layers()[-1]
            if len(base.get_layers()) < 2:
                raise CommandError(
                    "InvalidArgument",
                    "transparent leaves out the bottom layer, but it's the image's only layer",
                    "Leave out transparent, or draw the logo on its own layer first.",
                )
            bottom.set_visible(False)
        files: list[JsonDict] = []
        for size, path in zip(sizes, targets, strict=True):
            copy = scaled_copy(base, size)
            try:
                files.append(
                    {
                        "path": str(path),
                        "width": copy.get_width(),
                        "height": copy.get_height(),
                        "bytes": save_file(copy, path),
                    }
                )
            finally:
                copy.delete()
        if favicon:
            icon = favicon_image(base)
            try:
                files.append(
                    {
                        "path": str(icon_path),
                        "sizes": list(FAVICON_SIZES),
                        "bytes": save_file(icon, icon_path),
                    }
                )
            finally:
                icon.delete()
    finally:
        base.delete()
    return {"image_id": image.get_id(), "files": files}


# ---------------------------------------------------------------- checkpoints
# GIMP has no undo a plug-in can call, so going back works through snapshots: an XCF
# file of a *copy* of the image (saving the image itself would mark it as saved and
# rename it to the snapshot file; verified). They last only while this bridge runs
# (GIMP reuses image ids after a restart, so an old snapshot could match the wrong
# image), in a folder per port, so a test bridge never deletes the real bridge's files.

MAX_CHECKPOINTS = 10  # per image; the oldest is dropped (server: same)
CHECKPOINT_FOLDER = Path(tempfile.gettempdir()) / f"gimp_mcp_checkpoints_{PORT}"


@dataclass(frozen=True)
class Checkpoint:
    """One saved snapshot of an image."""

    path: Path  # the XCF file in CHECKPOINT_FOLDER
    time: str  # local time it was taken, e.g. "14:03:22"
    bytes: int  # size of the file


# image id -> checkpoint name -> checkpoint, oldest first (dicts keep insertion order).
# Module state is fine here: every bridge run is a fresh plug-in process.
CHECKPOINTS: dict[int, dict[str, Checkpoint]] = {}


def clear_checkpoints() -> None:
    """Forget every checkpoint and delete the files (when the bridge starts and stops)."""
    CHECKPOINTS.clear()
    shutil.rmtree(CHECKPOINT_FOLDER, ignore_errors=True)


def all_layers(layers: list[Gimp.Layer]) -> list[Gimp.Layer]:
    """Every layer, top first, a group's own layers right after the group."""
    found = []
    for layer in layers:
        found.append(layer)
        if layer.is_group():
            found += all_layers(layer.get_children())
    return found


def vector_paths(image: Gimp.Image) -> list[tuple[Gimp.VectorLayer, Gimp.Path]]:
    """Each vector layer with the path its shape comes from."""
    return [
        (layer, layer.get_path())
        for layer in all_layers(image.get_layers())
        if isinstance(layer, Gimp.VectorLayer) and layer.get_path() is not None
    ]


def save_snapshot(image: Gimp.Image, path: Path) -> int:
    """Save a copy of `image` as XCF; the image keeps its file name and unsaved mark."""
    copy = image.duplicate()  # briefly the "newest image" too, so it must always go again
    try:
        # duplicate() adds " copy" to the paths of vector layers (verified): undo that.
        for (_, original), (_, copied) in zip(vector_paths(image), vector_paths(copy), strict=True):
            copied.set_name(original.get_name())
        return save_file(copy, path)
    finally:
        copy.delete()


def next_checkpoint_name(saved: dict[str, Checkpoint]) -> str:
    """The next number as a name: one more than the highest number used so far."""
    numbers = [int(name) for name in saved if name.isdigit()]
    return str(max(numbers, default=0) + 1)


def checkpoint_list(image: Gimp.Image) -> list[JsonDict]:
    """The image's checkpoints, oldest first, as get_image_state lists them."""
    saved = CHECKPOINTS.get(image.get_id(), {})
    return [
        {"name": name, "time": checkpoint.time, "bytes": checkpoint.bytes}
        for name, checkpoint in saved.items()
    ]


def handle_checkpoint(args: JsonDict) -> JsonDict:
    """Save a snapshot of an image to go back to later with restore. Changes nothing."""
    image = find_image(args)
    saved = CHECKPOINTS.setdefault(image.get_id(), {})
    name = read_name(args) or next_checkpoint_name(saved)
    CHECKPOINT_FOLDER.mkdir(parents=True, exist_ok=True)
    path = CHECKPOINT_FOLDER / f"{image.get_id()}_{uuid.uuid4().hex[:8]}.xcf"
    size = save_snapshot(image, path)

    replaced = saved.pop(name, None)  # the same name again: the new one replaces it
    if replaced is not None:
        replaced.path.unlink(missing_ok=True)
    saved[name] = Checkpoint(path, time.strftime("%H:%M:%S"), size)
    dropped = []
    while len(saved) > MAX_CHECKPOINTS:
        oldest = next(iter(saved))
        saved.pop(oldest).path.unlink(missing_ok=True)
        dropped.append(oldest)

    result: JsonDict = {
        "image_id": image.get_id(),
        "name": name,
        "replaced": replaced is not None,
        "bytes": size,
        "checkpoints": checkpoint_list(image),
    }
    if dropped:
        result["note"] = (
            f"Only the newest {MAX_CHECKPOINTS} checkpoints of an image are kept; dropped: "
            + ", ".join(dropped)
        )
    return result


def find_checkpoint(image: Gimp.Image, name: object) -> Checkpoint:
    """The image's checkpoint called `name`, or a helpful error."""
    saved = CHECKPOINTS.get(image.get_id(), {})
    if not isinstance(name, str) or name not in saved:
        names = ", ".join(saved)
        raise CommandError(
            "InvalidArgument",
            f"image {image.get_id()} has no checkpoint named {name!r}",
            f"Its checkpoints: {names}." if names else "It has none yet: call checkpoint first.",
        )
    checkpoint = saved[name]
    if not checkpoint.path.exists():  # e.g. a temp-folder cleanup removed it
        del saved[name]
        raise CommandError(
            "CheckpointMissing",
            f"the file of checkpoint {name!r} is gone",
            "Take a new checkpoint before the next risky change.",
        )
    return checkpoint


def load_snapshot(image: Gimp.Image, name: object) -> Gimp.Image:
    """Open the image's checkpoint called `name` as a temporary image (caller deletes it)."""
    checkpoint = find_checkpoint(image, name)
    file = Gio.File.new_for_path(str(checkpoint.path))
    snapshot = Gimp.file_load(Gimp.RunMode.NONINTERACTIVE, file)
    if snapshot is None:  # GIMP returns None (no exception) for a damaged file
        raise CommandError(
            "CheckpointMissing",
            f"the file of checkpoint {name!r} can't be read (damaged)",
            "Take a new checkpoint before the next risky change.",
        )
    return snapshot


def check_mode_can_change(image: Gimp.Image, snapshot: Gimp.Image) -> None:
    """Refuse before anything changes if the image can't get the snapshot's mode back."""
    wanted = snapshot.get_base_type()
    if wanted == Gimp.ImageBaseType.INDEXED and image.get_base_type() != wanted:
        raise CommandError(
            "ModeChanged",
            "this checkpoint is an indexed image and the image isn't indexed any more",
            "Convert the image back to indexed colors (Image > Mode > Indexed), then restore.",
        )


def match_mode(image: Gimp.Image, snapshot: Gimp.Image) -> None:
    """Give `image` the snapshot's color mode and precision (e.g. after a grayscale change)."""
    wanted = snapshot.get_base_type()
    if image.get_base_type() != wanted:
        if wanted == Gimp.ImageBaseType.RGB:
            image.convert_rgb()
        else:  # GRAY; INDEXED was refused by check_mode_can_change
            image.convert_grayscale()
    if image.get_precision() != snapshot.get_precision():
        image.convert_precision(snapshot.get_precision())


def pair_up(original: Gimp.Layer, copy: Gimp.Layer, copies: dict[int, Gimp.Layer]) -> None:
    """Give `copy` (and its children) the original names back; remember who is whose copy.

    Copying a layer into another image adds " copy" to its name (verified).
    """
    copy.set_name(original.get_name())
    copies[original.get_id()] = copy
    if original.is_group():
        for child, child_copy in zip(original.get_children(), copy.get_children(), strict=True):
            pair_up(child, child_copy, copies)


def copy_selection(snapshot: Gimp.Image, image: Gimp.Image) -> None:
    """Make the image's selection exactly the snapshot's, soft edges included.

    The bytes are copied as they are, each side keeping its own format name: an XCF
    reloads a "Y u8" selection's bytes labelled "Y' u8" (verified), so a normal GEGL
    copy would "convert" them and darken soft edges (52 became 9).
    """
    Gimp.Selection.none(image)  # also: writing to the selection isn't limited by itself
    if Gimp.Selection.is_empty(snapshot):
        return
    rect = Gegl.Rectangle.new(0, 0, image.get_width(), image.get_height())
    source = snapshot.get_selection()
    data = source.get_buffer().get(
        rect, 1.0, Babl.get_name(source.get_format()), Gegl.AbyssPolicy.NONE
    )
    target = image.get_selection()
    shadow = target.get_shadow_buffer()
    shadow.set(rect, Babl.get_name(target.get_format()), data)
    shadow.flush()
    target.merge_shadow(True)  # True = undoable
    target.update(0, 0, image.get_width(), image.get_height())


def restore_from(image: Gimp.Image, snapshot: Gimp.Image) -> None:
    """Make `image` look like `snapshot`: size, mode, layers, paths, selection.

    The image keeps its id and its window; layers are copies, so they get new ids.
    """
    check_mode_can_change(image, snapshot)
    for layer in image.get_layers():
        image.remove_layer(layer)
    for path in image.get_paths():
        image.remove_path(path)
    match_mode(image, snapshot)
    image.resize(snapshot.get_width(), snapshot.get_height(), 0, 0)

    copies: dict[int, Gimp.Layer] = {}
    for position, layer in enumerate(snapshot.get_layers()):
        copy = Gimp.Layer.new_from_drawable(layer, image)  # groups come with their children
        image.insert_layer(copy, None, position)
        pair_up(layer, copy, copies)
    image.set_selected_layers([copies[layer.get_id()] for layer in snapshot.get_selected_layers()])

    # A vector layer's copy brought its path along, named "<name> copy" (verified); the
    # other paths come across as SVG text (paths can't be copied between images).
    # Bottom first, because each import goes on top.
    for layer, path in vector_paths(snapshot):
        copies[layer.get_id()].get_path().set_name(path.get_name())
    owned = {path.get_id() for _, path in vector_paths(snapshot)}
    for path in reversed(snapshot.get_paths()):
        if path.get_id() not in owned:
            svg = snapshot.export_path_to_string(path)
            image.import_paths_from_string(svg, len(svg.encode()), False, False)
    copy_selection(snapshot, image)


def handle_restore(args: JsonDict) -> JsonDict:
    """Bring an image back to one of its checkpoints, in place, as one undo step."""
    image = find_image(args)
    snapshot = load_snapshot(image, args.get("name"))
    try:
        with one_undo_step(image):
            restore_from(image, snapshot)
    finally:
        snapshot.delete()
    return {
        "image_id": image.get_id(),
        "name": args["name"],
        "width": image.get_width(),
        "height": image.get_height(),
        # New ids: the layers are copies. Same keys as changed_layer() (layer_id, layer_name).
        "layers": [
            {"layer_id": layer.get_id(), "layer_name": layer.get_name()}
            for layer in all_layers(image.get_layers())
        ],
        "selection": selection_box(image),
    }


# ---------------------------------------------------------------- palettes

DEFAULT_PICK_COUNT = 5  # colors picked from an image (server: same)
MAX_PICK_COUNT = 32
MAX_PALETTE_COLORS = 256
PICK_SAMPLE_SIZE = 512  # px; bigger images are sampled at this size (nearest neighbour)


def find_palette(name: object) -> Gimp.Palette:
    """GIMP's palette with this exact name, or InvalidArgument listing close (or all) names."""
    palette = Gimp.Palette.get_by_name(name) if isinstance(name, str) and name else None
    if palette is None:
        names = [p.get_name() for p in Gimp.palettes_get_list("")]
        close = []
        if isinstance(name, str) and name:
            # GIMP's own filter only finds names containing the text; difflib also
            # catches typos ("Suny" -> "Sunny"), so the model gets a short list.
            wanted = name.lower()
            close = [n for n in names if wanted in n.lower()]
            close += [n for n in difflib.get_close_matches(name, names, n=5) if n not in close]
        names = close or names
        raise CommandError(
            "InvalidArgument",
            f"no palette named {name!r}",
            f"{'Close' if close else 'Existing'} palettes: {', '.join(names[:30])}. "
            "Make one with save_palette.",
        )
    return palette


def read_palette_name(args: JsonDict) -> str:
    """args["name"]: a palette name, 1 to MAX_NAME_LENGTH characters."""
    name = args.get("name")
    if not isinstance(name, str) or not 0 < len(name.strip()) <= MAX_NAME_LENGTH:
        raise CommandError(
            "InvalidArgument",
            f"'name' must be text of 1 to {MAX_NAME_LENGTH} characters",
            'e.g. {"name": "Sunny brand"}',
        )
    return name


def read_named_colors(args: JsonDict) -> list[tuple[str, str]]:
    """args["colors"]: {"entry name": "#rrggbb", ...} in order, checked."""
    colors = args.get("colors")
    if (
        not isinstance(colors, dict)
        or not 1 <= len(colors) <= MAX_PALETTE_COLORS
        or not all(isinstance(k, str) and 0 < len(k) <= MAX_NAME_LENGTH for k in colors)
        or not all(is_hex_color(v) for v in colors.values())
    ):
        raise CommandError(
            "InvalidArgument",
            f"'colors' must map 1 to {MAX_PALETTE_COLORS} names to hex colors",
            'e.g. {"colors": {"primary": "#ff6600", "ink": "#222222", "paper": "#ffffff"}}',
        )
    return list(colors.items())


def most_common_colors(source: Gimp.Image, count: int) -> list[JsonDict]:
    """The `count` most common colors of `source`'s visible layers, with their share in %.

    GIMP's Palettes > Import from image does the same (most frequent exact colors), which
    keeps a logo's real colors; Indexed mode's "optimum palette" shifts them and adds
    edge blends (verified). Fully transparent pixels don't count. `source` is a
    temporary image: it gets merged and maybe shrunk.
    """
    merged = source.merge_visible_layers(Gimp.MergeType.CLIP_TO_IMAGE)
    if merged is None:
        raise CommandError(
            "NothingVisible", "no visible layers to pick colors from", "Show a layer."
        )
    merged.resize_to_image_size()
    width, height = source.get_width(), source.get_height()
    if max(width, height) > PICK_SAMPLE_SIZE:  # sample big images; exact colors stay exact
        factor = PICK_SAMPLE_SIZE / max(width, height)
        width, height = max(1, round(width * factor)), max(1, round(height * factor))
        with user_context_kept():
            Gimp.context_set_interpolation(Gimp.InterpolationType.NONE)
            source.scale(width, height)
    data = merged.get_buffer().get(
        Gegl.Rectangle.new(0, 0, width, height), 1.0, "R'G'B'A u8", Gegl.AbyssPolicy.NONE
    )
    counts = collections.Counter(
        data[i : i + 3].hex() for i in range(0, len(data), 4) if data[i + 3] > 0
    )
    total = sum(counts.values()) or 1
    return [
        {"name": f"color {number}", "hex": f"#{rgb}", "share": round(100 * n / total, 1)}
        for number, (rgb, n) in enumerate(counts.most_common(count), start=1)
    ]


def picked_colors(args: JsonDict) -> list[JsonDict]:
    """The main colors of from_layer_id (that layer alone) or from_image_id (visible layers)."""
    count = require_int(args.get("count", DEFAULT_PICK_COUNT), "count", example=5)
    if not 1 <= count <= MAX_PICK_COUNT:
        raise CommandError(
            "InvalidArgument", f"'count' must be from 1 to {MAX_PICK_COUNT}", 'e.g. {"count": 5}'
        )
    layer_id = args.get("from_layer_id")
    if layer_id is not None:
        temporary = image_with_only(find_layer(layer_id))
    else:
        temporary = find_image({"image_id": args.get("from_image_id")}).duplicate()
    try:
        return most_common_colors(temporary, count)
    finally:
        temporary.delete()


def handle_save_palette(args: JsonDict) -> JsonDict:
    """Save a named GIMP palette from named colors, or from an image's main colors.

    It's a file in the user's GIMP palettes folder and shows in GIMP's Palettes panel.
    An existing palette is replaced only with overwrite=true; GIMP's own never.
    """
    name = read_palette_name(args)
    sources = [key for key in ("colors", "from_image_id", "from_layer_id") if key in args]
    if len(sources) != 1:
        raise CommandError(
            "InvalidArgument",
            "give exactly one of 'colors', 'from_image_id' or 'from_layer_id'",
            'e.g. {"name": "Sunny", "colors": {"primary": "#ff6600"}} or '
            '{"name": "Sunny", "from_image_id": 1, "count": 5}',
        )
    existing = Gimp.Palette.get_by_name(name)
    if existing is not None and not existing.is_editable():
        raise CommandError(
            "InvalidArgument", f"{name!r} is one of GIMP's own palettes", "Pick another name."
        )
    if existing is not None and args.get("overwrite") is not True:
        raise CommandError(
            "PaletteExists",
            f"a palette named {name!r} already exists",
            "Pick another name, or pass overwrite=true if replacing it is really wanted.",
        )
    if sources == ["colors"]:
        entries: list[JsonDict] = [{"name": n, "hex": h} for n, h in read_named_colors(args)]
    else:
        entries = picked_colors(args)
    if existing is not None:
        existing.delete()  # removes its file; the new one takes its place
    palette = Gimp.Palette.new(name)
    for entry in entries:
        palette.add_entry(entry["name"], Gegl.Color.new(entry["hex"]))
    return {"name": palette.get_name(), "colors": entries, "replaced": existing is not None}


def palette_entries(palette: Gimp.Palette) -> list[JsonDict]:
    """A palette's entries as [{"name", "hex"}], in order."""
    return [
        {"name": palette.get_entry_name(index)[1], "hex": color_to_hex(color)}
        for index, color in enumerate(palette.get_colors())
    ]


def handle_get_palette(args: JsonDict) -> JsonDict:
    """One palette's named colors as hex; without a name, the names of every palette."""
    if args.get("name") is None:
        return {"palettes": [p.get_name() for p in Gimp.palettes_get_list("")]}
    palette = find_palette(args.get("name"))
    return {
        "name": palette.get_name(),
        "editable": palette.is_editable(),
        "colors": palette_entries(palette),
    }


def nearest_palette_color(color: Gegl.Color, palette: Gimp.Palette) -> str:
    """The palette color GIMP itself would pick for `color`, as hex.

    A 1-pixel image goes through Indexed mode with the palette, exactly as snapped
    pixels do; GIMP's choice differs from plain RGB distance (verified).
    """
    one = Gimp.Image.new(1, 1, Gimp.ImageBaseType.RGB)
    try:
        layer = Gimp.Layer.new(
            one, "color", 1, 1, Gimp.ImageType.RGB_IMAGE, 100.0, Gimp.LayerMode.NORMAL
        )
        one.insert_layer(layer, None, 0)
        layer.set_pixel(0, 0, color)
        one.convert_indexed(
            Gimp.ConvertDitherType.NONE,
            Gimp.ConvertPaletteType.CUSTOM,
            0,
            False,
            False,
            palette.get_name(),
        )
        return color_to_hex(layer.get_pixel(0, 0))
    finally:
        one.delete()


def snap_pixels(layer: Gimp.Layer, palette: Gimp.Palette) -> None:
    """Change every pixel of `layer` to its nearest palette color, keeping soft edges.

    GIMP's Image > Mode > Indexed (no dithering, custom palette) runs on a copy in a
    temporary image. Indexed images only have on/off transparency, so the copy's
    transparency waits in a layer mask meanwhile (Add Layer Mask > Transfer alpha) and
    is applied back after: soft edges stay soft (verified). The result goes back into
    the layer through its shadow buffer: same layer, undoable, inside the selection.
    """
    temporary = image_with_only(layer)
    try:
        copy = temporary.get_layers()[0]
        if copy.has_alpha():
            copy.add_mask(copy.create_mask(Gimp.AddMaskType.ALPHA_TRANSFER))
        temporary.convert_indexed(
            Gimp.ConvertDitherType.NONE,
            Gimp.ConvertPaletteType.CUSTOM,
            0,
            False,
            True,
            palette.get_name(),
        )
        temporary.convert_rgb()
        if copy.get_mask() is not None:
            copy.remove_mask(Gimp.MaskApplyMode.APPLY)
        graph = Gegl.Node()
        source = graph.create_child("gegl:buffer-source")
        source.set_property("buffer", copy.get_buffer())
        write_to_shadow(layer, graph, source)
    finally:
        temporary.delete()


def handle_snap_to_palette(args: JsonDict) -> JsonDict:
    """Change one layer's colors to the nearest colors of a palette; one undo step.

    Vector shapes and text keep being editable: their colors are set to the nearest
    palette color. Pixel layers go through GIMP's Indexed conversion (soft edges kept).
    """
    layer = find_layer(args.get("layer_id"))
    palette = find_palette(args.get("palette"))
    if not palette.get_colors():
        raise CommandError(
            "InvalidArgument", f"palette {palette.get_name()!r} has no colors", "Add colors first."
        )
    if layer.is_group():
        raise CommandError(
            "InvalidArgument",
            f"layer {layer.get_id()} is a layer group",
            "Snap the layers inside it one by one (ids from get_image_state).",
        )
    image = layer.get_image()
    colors: JsonDict = {}
    with one_undo_step(image):
        if is_vector_shape(layer):
            kind = "vector"
            if layer.get_enable_fill():
                colors["fill_color"] = nearest_palette_color(layer.get_fill_color(), palette)
            if layer.get_enable_stroke():
                colors["stroke_color"] = nearest_palette_color(layer.get_stroke_color(), palette)
            set_vector_style(
                layer, fill=colors.get("fill_color"), stroke=colors.get("stroke_color")
            )
        elif isinstance(layer, Gimp.TextLayer):
            kind = "text"
            colors["color"] = nearest_palette_color(layer.get_color(), palette)
            layer.set_color(Gegl.Color.new(colors["color"]))
        else:
            kind = "pixels"
            snap_pixels(layer, palette)
    return {
        **changed_layer(layer),
        "palette": palette.get_name(),
        "kind": kind,
        "colors": colors,  # the new colors of a vector shape or text; empty for pixels
        "selection": selection_box(image) if kind == "pixels" else None,
    }


# ---------------------------------------------------------------- selection

CHANNEL_OPS = {
    "replace": Gimp.ChannelOps.REPLACE,
    "add": Gimp.ChannelOps.ADD,
    "subtract": Gimp.ChannelOps.SUBTRACT,
    "intersect": Gimp.ChannelOps.INTERSECT,
}
REGION_SHAPES = ("rectangle", "ellipse", "all", "none", "invert")
MAX_THRESHOLD = 255  # select_by_color: how different a color may be (server: same)


def read_operation(args: JsonDict) -> Gimp.ChannelOps:
    """How a new selection combines with the current one (default: replace it)."""
    return CHANNEL_OPS[
        require_choice(args.get("operation", "replace"), "operation", (*CHANNEL_OPS,))
    ]


def handle_select_region(args: JsonDict) -> JsonDict:
    """Select a rectangle or ellipse (top-left box), everything, nothing, or the opposite."""
    shape = require_choice(args.get("shape"), "shape", REGION_SHAPES)
    image = find_image(args)
    with one_undo_step(image):
        if shape in ("rectangle", "ellipse"):
            x, y = (require_int(args.get(k), k, example=10) for k in ("x", "y"))
            width = require_size(args.get("width"), "width")
            height = require_size(args.get("height"), "height")
            operation = read_operation(args)
            select = image.select_rectangle if shape == "rectangle" else image.select_ellipse
            with user_context_kept():
                Gimp.context_set_antialias(True)
                select(operation, x, y, width, height)
        elif shape == "all":
            Gimp.Selection.all(image)
        elif shape == "none":
            Gimp.Selection.none(image)
        else:
            Gimp.Selection.invert(image)
    return {"image_id": image.get_id(), "selection": selection_box(image)}


def handle_select_by_color(args: JsonDict) -> JsonDict:
    """Select pixels of one color: everywhere ("color"), or the connected area at x, y."""
    color = args.get("color")
    has_point = args.get("x") is not None or args.get("y") is not None
    if (color is None) == (not has_point):
        raise CommandError(
            "InvalidArgument",
            "give either 'color' (every pixel of that color) or 'x' and 'y' (the connected"
            " area around that point, like the magic wand), not both or neither",
            'e.g. {"color": "#ffffff"} or {"x": 5, "y": 5}',
        )
    if color is not None and not is_hex_color(color):
        raise CommandError(
            "InvalidArgument", f"'color' must be a hex color, not {color!r}", "e.g. '#ffffff'"
        )
    threshold = require_int(args.get("threshold", 15), "threshold", example=15)
    if not 0 <= threshold <= MAX_THRESHOLD:
        raise CommandError(
            "InvalidArgument",
            f"'threshold' must be 0 to {MAX_THRESHOLD}, not {threshold}",
            "e.g. 15",
        )
    operation = read_operation(args)
    layer_id = args.get("layer_id")
    if layer_id is not None:
        layer = find_layer(layer_id)
        image, sample_merged = layer.get_image(), False
    else:  # look at the whole visible image, like GIMP's "Sample merged"
        image = find_image(args)
        layers = image.get_layers()
        if not layers:
            raise CommandError(
                "NothingVisible",
                f"image {image.get_id()} has no layers",
                "Add a layer first (add_layer or draw_shape).",
            )
        layer, sample_merged = layers[0], True
    with one_undo_step(image), user_context_kept():
        Gimp.context_set_antialias(True)
        Gimp.context_set_sample_threshold_int(threshold)
        Gimp.context_set_sample_merged(sample_merged)
        if color is not None:
            image.select_color(operation, layer, Gegl.Color.new(color))
        else:
            x = require_int(args.get("x"), "x", example=5)
            y = require_int(args.get("y"), "y", example=5)
            image.select_contiguous_color(operation, layer, x, y)
    return {"image_id": image.get_id(), "selection": selection_box(image)}


# ---------------------------------------------------------------- transform

TRANSFORMS = ("scale", "rotate", "flip", "crop")
FLIP_DIRECTIONS = ("horizontal", "vertical")


def transform_step(layer: Gimp.Layer, operation: str, args: JsonDict) -> Callable[[], Gimp.Layer]:
    """Check one transform's arguments now; return the function that does it later.

    Splitting "check" from "do" means GIMP is only touched once every argument is
    fine, so a bad value can't leave a half-done change. The function returns the
    layer afterwards (GIMP's transform calls hand back the transformed layer).
    """
    _, old_x, old_y = layer.get_offsets()
    if operation == "scale":
        width = require_size(args.get("width"), "width")
        height = require_size(args.get("height"), "height")

        def scale() -> Gimp.Layer:
            layer.scale(width, height, True)  # GIMP scales about the center...
            layer.set_offsets(old_x, old_y)  # ...so put the top-left corner back
            return layer

        return scale
    if operation == "rotate":
        angle = args.get("angle")
        if not isinstance(angle, int | float) or isinstance(angle, bool):
            raise CommandError(
                "InvalidArgument", "'angle' must be a number of degrees", 'e.g. {"angle": 90}'
            )
        radians = math.radians(angle)  # positive = clockwise on screen (verified)
        return lambda: layer.transform_rotate(radians, True, 0.0, 0.0)
    if operation == "flip":
        direction = require_choice(args.get("direction"), "direction", FLIP_DIRECTIONS)
        orientation = (
            Gimp.OrientationType.HORIZONTAL
            if direction == "horizontal"
            else Gimp.OrientationType.VERTICAL
        )
        return lambda: layer.transform_flip_simple(orientation, True, 0.0)
    # crop: keep the box x, y, width, height (image pixels) of the layer
    x, y = (require_int(args.get(k), k, example=10) for k in ("x", "y"))
    width = require_size(args.get("width"), "width")
    height = require_size(args.get("height"), "height")

    def crop() -> Gimp.Layer:
        # Gimp.Layer.resize, not layer.resize: a text layer's own resize(width, height)
        # (its text box) hides the 4-argument one (verified).
        Gimp.Layer.resize(layer, width, height, old_x - x, old_y - y)  # top-left lands on x, y
        return layer

    return crop


def handle_transform_layer(args: JsonDict) -> JsonDict:
    """Scale (top-left stays put), rotate (clockwise, about its center), flip or crop a layer."""
    layer = find_layer(args.get("layer_id"))
    operation = require_choice(args.get("operation"), "operation", TRANSFORMS)
    change = transform_step(layer, operation, args)
    image = layer.get_image()
    with one_undo_step(image), user_context_kept():
        Gimp.context_set_interpolation(Gimp.InterpolationType.CUBIC)
        Gimp.context_set_transform_resize(Gimp.TransformResize.ADJUST)  # grow to fit, no cut
        layer = change()
    return changed_layer(layer)


def handle_resize_canvas(args: JsonDict) -> JsonDict:
    """Change the canvas size; layers keep their size and move by offset_x, offset_y."""
    image = find_image(args)
    width = require_size(args.get("width"), "width")
    height = require_size(args.get("height"), "height")
    offset_x = require_int(args.get("offset_x", 0), "offset_x", example=0)
    offset_y = require_int(args.get("offset_y", 0), "offset_y", example=0)
    with one_undo_step(image):
        image.resize(width, height, offset_x, offset_y)
    return {"image_id": image.get_id(), "width": width, "height": height}


# ---------------------------------------------------------------- text

JUSTIFY = {
    "left": Gimp.TextJustification.LEFT,
    "center": Gimp.TextJustification.CENTER,
    "right": Gimp.TextJustification.RIGHT,
}
MAX_TEXT_SIZE = 2000  # px (server: same)


def find_font(name: object) -> Gimp.Font:
    """The installed font with this exact name, or InvalidArgument listing close names."""
    font = Gimp.Font.get_by_name(name) if isinstance(name, str) and name else None
    if font is None:
        word = name.split()[0] if isinstance(name, str) and name.strip() else ""
        close = [f.get_name() for f in Gimp.fonts_get_list(word)][:10] if word else []
        raise CommandError(
            "InvalidArgument",
            f"no font named {name!r}",
            f"Close names: {', '.join(close)}." if close else 'Try "Sans-serif" or "Serif".',
        )
    return font


def handle_add_text(args: JsonDict) -> JsonDict:
    """Add a text layer. x/y left out = centered on the canvas that way."""
    text = args.get("text")
    if not isinstance(text, str) or not text.strip():
        raise CommandError("InvalidArgument", "'text' must be some text", 'e.g. {"text": "Hello"}')
    size = args.get("size", 48)
    if (
        not isinstance(size, int | float)
        or isinstance(size, bool)
        or not 1 <= size <= MAX_TEXT_SIZE
    ):
        raise CommandError(
            "InvalidArgument", f"'size' must be 1 to {MAX_TEXT_SIZE} pixels", 'e.g. {"size": 48}'
        )
    color = args.get("color", "#000000")
    if not is_hex_color(color):
        raise CommandError(
            "InvalidArgument", f"'color' must be hex, not {color!r}", "e.g. '#000000'"
        )
    font = find_font(args.get("font", "Sans-serif"))
    align = require_choice(args.get("align", "left"), "align", (*JUSTIFY,))
    box_width, box_height = args.get("box_width"), args.get("box_height")
    if (box_width is None) != (box_height is None):
        raise CommandError(
            "InvalidArgument",
            "give both 'box_width' and 'box_height' (text wraps inside the box) or neither",
            'e.g. {"box_width": 300, "box_height": 120}',
        )
    box = None
    if box_width is not None:
        box = (require_size(box_width, "box_width"), require_size(box_height, "box_height"))
    x, y = args.get("x"), args.get("y")
    x = None if x is None else require_int(x, "x", example=10)
    y = None if y is None else require_int(y, "y", example=10)
    name = args.get("name")
    if name is not None and (not isinstance(name, str) or not 0 < len(name) <= MAX_NAME_LENGTH):
        raise CommandError("InvalidArgument", "'name' must be 1 to 100 characters", "e.g. 'title'")
    image = find_image(args)

    with one_undo_step(image):  # everything is checked: nothing below should fail halfway
        layer = Gimp.TextLayer.new(image, text, font, float(size), Gimp.Unit.pixel())
        image.insert_layer(layer, None, 0)
        layer.set_color(Gegl.Color.new(color))
        layer.set_justification(JUSTIFY[align])
        if box is not None:
            layer.resize(float(box[0]), float(box[1]))  # a fixed box: the text wraps inside
        if x is None:  # centered, now that the text's size is known
            x = (image.get_width() - layer.get_width()) // 2
        if y is None:
            y = (image.get_height() - layer.get_height()) // 2
        layer.set_offsets(x, y)
        if name is not None:
            layer.set_name(name)
    return {**changed_layer(layer), "font": font.get_name()}


def handle_get_image_state(args: JsonDict) -> JsonDict:
    """Describe an image as JSON: size, layers, selection, colors. Changes nothing."""
    image = find_image(args)
    file = image.get_file()  # None until the image is saved or opened from disk
    return {
        "image_id": image.get_id(),
        "name": image.get_name(),
        "file": file.get_path() if file else None,
        "width": image.get_width(),
        "height": image.get_height(),
        "mode": image.get_base_type().value_nick,  # "rgb", "gray" or "indexed"
        "unsaved_changes": image.is_dirty(),
        "selection": selection_box(image),
        "foreground": color_to_hex(Gimp.context_get_foreground()),
        "background": color_to_hex(Gimp.context_get_background()),
        "selected_layer_ids": [layer.get_id() for layer in image.get_selected_layers()],
        "layers": [describe_layer(layer) for layer in image.get_layers()],  # top first
        "checkpoints": checkpoint_list(image),  # oldest first
        "open_images": [
            {
                "image_id": i.get_id(),
                "name": i.get_name(),
                "width": i.get_width(),
                "height": i.get_height(),
            }
            for i in Gimp.get_images()  # newest first
        ],
    }


def changed_layer(layer: Gimp.Layer) -> JsonDict:
    """The reply for a command that made or changed one layer: same key names as draw_shape's."""
    _, x, y = layer.get_offsets()
    return {
        "image_id": layer.get_image().get_id(),
        "layer_id": layer.get_id(),
        "layer_name": layer.get_name(),
        "x": x,
        "y": y,
        "width": layer.get_width(),
        "height": layer.get_height(),
        **became_pixels(layer),
    }


def is_vector_shape(layer: Gimp.Layer) -> bool:
    """True for a GIMP vector layer whose shape can still be edited (not turned into pixels)."""
    return isinstance(layer, Gimp.VectorLayer) and not layer.is_rasterized()


def became_pixels(layer: Gimp.Layer) -> JsonDict:
    """A note for the model when a vector layer has been turned into pixels.

    GIMP does that, without asking, when a vector layer is painted on, filled or
    filtered (verified); the shape is then no longer editable.
    """
    if isinstance(layer, Gimp.VectorLayer) and layer.is_rasterized():
        return {
            "note": "This vector layer is now pixels (painting, filling or a filter does "
            "that), so its shape and colors can't be edited as a vector any more. "
            "Ctrl+Z in GIMP brings the vector shape back."
        }
    return {}


def describe_layer(layer: Gimp.Layer) -> JsonDict:
    """One layer as JSON; a group also lists its own layers under "children" (top first)."""
    _, x, y = layer.get_offsets()  # (ok, x, y): position of the layer's top-left corner
    info: JsonDict = {
        "id": layer.get_id(),
        "name": layer.get_name(),
        "visible": layer.get_visible(),
        "opacity": round(layer.get_opacity(), 1),  # 0-100
        "mode": layer.get_mode().value_nick,  # e.g. "normal", "multiply"
        "x": x,
        "y": y,
        "width": layer.get_width(),
        "height": layer.get_height(),
        "has_alpha": layer.has_alpha(),
    }
    if is_vector_shape(layer):  # only on vector layers, like "children" only on groups
        info["vector"] = True
    if layer.is_group():
        info["children"] = [describe_layer(child) for child in layer.get_children()]
    return info


def selection_box(image: Gimp.Image) -> JsonDict | None:
    """The selection's bounding box in image pixels, or None when nothing is selected."""
    _, non_empty, x1, y1, x2, y2 = Gimp.Selection.bounds(image)
    if not non_empty:
        return None
    return {"x": x1, "y": y1, "width": x2 - x1, "height": y2 - y1}


def color_to_hex(color: Gegl.Color) -> str:
    """'#rrggbb' (or '#rrggbbaa' if see-through): the same form colors are given in."""
    data = bytes(color.get_bytes(Babl.format("R'G'B'A u8")).get_data())  # sRGB, 0-255
    return "#" + (data[:3].hex() if data[3] == 255 else data.hex())


# ---------------------------------------------------------------- procedures
# GIMP's procedure database (PDB): every script function GIMP and its plug-ins offer.
# Some are never shown (and call_procedure refuses them): code runners, consoles
# and servers would get around GIMP_MCP_ALLOW_PYTHON; gimp-quit ends GIMP; deleting an
# image or its window throws away unsaved work with no undo; the rest only open a
# window, a dialog or a browser, or reach outside GIMP (screen, scanner, mail).

HIDDEN_PROCEDURES = (
    "gimp-quit",
    "gimp-image-delete",
    "gimp-display-delete",
    "python-fu-eval",
    "python-fu-console",
    "plug-in-script-fu-eval",
    "plug-in-script-fu-console",
    "plug-in-script-fu-text-console",
    "plug-in-script-fu-server",
    "plug-in-web-browser",
    "plug-in-dbbrowser",
    "plug-in-gegl-filter-browser",
    "plug-in-plug-in-details",
    "plug-in-animationplay",
    "plug-in-busy-dialog",
    "plug-in-mail-image",
    "plug-in-screenshot",
    "file-print-gtk",
    "file-print-gtk-page-setup",
    "wia-acquire",
)
# extension-*: GIMP's background services (Script-Fu, help); python-fu-mcp-*: this bridge.
HIDDEN_PREFIXES = ("extension-", "gimp-help", "gimp-online-", "python-fu-mcp-")
HIDDEN_SUFFIXES = ("-popup",)  # resource chooser dialogs (brush, font, ...)
MAX_SEARCH_RESULTS = 15  # per search (server docstring: same)
MAX_HELP_LENGTH = 1000  # characters of a procedure's help text; most are under 100
MAX_QUERY_LENGTH = 200

# GIMP's own argument types, by GType name, as the kinds describe_procedure reports.
OBJECT_KINDS = {
    "GimpImage": "image",
    "GimpDrawable": "drawable",
    "GimpLayer": "layer",
    "GimpTextLayer": "layer",
    "GimpVectorLayer": "layer",
    "GimpGroupLayer": "layer",
    "GimpLinkLayer": "layer",
    "GimpChannel": "channel",
    "GimpItem": "item",
    "GimpPath": "path",
    "GimpLayerMask": "layer mask",
    "GimpRasterizable": "layer",  # text and vector layers
    "GimpCoreObjectArray": "drawables",  # a list, e.g. the layers a plug-in works on
    "GFile": "file",
    "GimpExportOptions": "export options",  # file exports: leave out for the defaults
    "GimpBrush": "brush",
    "GimpFont": "font",
    "GimpPattern": "pattern",
    "GimpGradient": "gradient",
    "GimpPalette": "palette",
    "GimpResource": "resource",
    "GimpDoubleArray": "numbers",
    "GimpInt32Array": "integers",
    "GStrv": "texts",
    "GimpUnit": "unit",
}


def is_hidden(name: str) -> bool:
    """True for a procedure models never see or call (see HIDDEN_PROCEDURES)."""
    return (
        name in HIDDEN_PROCEDURES
        or name.startswith(HIDDEN_PREFIXES)
        or name.endswith(HIDDEN_SUFFIXES)
    )


def visible_procedures() -> list[str]:
    """The names of every procedure a model may see, sorted."""
    everything = Gimp.get_pdb().query_procedures(*[".*"] * 8)  # 8 fields, all matching
    return sorted(name for name in everything if not is_hidden(name))


def menu_text(procedure: Gimp.Procedure) -> str | None:
    """Where it sits in GIMP's menus, e.g. "Filters > Light and Shadow > Drop Shadow"."""
    paths = procedure.get_menu_paths()
    if not paths:
        return None
    # "<Image>/Filters/Light and Shadow/[Shadow]": drop the "<Image>" root and the
    # [sections] (groups inside a menu, not submenus), then add the item's own label
    # without "_" and "...".
    parts = [part for part in paths[0].split("/")[1:] if not part.startswith("[")]
    label = (procedure.get_menu_label() or "").replace("_", "").removesuffix("...")
    return " > ".join([*parts, label] if label else parts)


def searchable(text: str) -> str:
    """Lowercase, with dashes and underscores as spaces: "drop shadow" finds "drop-shadow"."""
    return text.lower().replace("-", " ").replace("_", " ")


def argument_kind(spec: GObject.ParamSpec) -> str:
    """What a procedure argument takes, in plain words ("other": no simple form)."""
    kind = setting_kind(spec)  # number, integer, boolean, color, choice (enums)
    if kind is not None:
        return kind
    type_name = spec.value_type.name
    if type_name == "gchararray":
        return "choice" if isinstance(spec, Gimp.ParamChoice) else "text"
    return OBJECT_KINDS.get(type_name, "other")


def describe_argument(spec: GObject.ParamSpec) -> JsonDict:
    """One argument (or return value) as JSON: name, description, kind, default, limits."""
    kind = argument_kind(spec)
    if kind != "color" and setting_kind(spec) is not None:
        return describe_setting(spec)  # numbers, on/off, enums: as describe_filter shows them
    info: JsonDict = {
        "name": spec.name,
        "description": spec.get_blurb() or spec.get_nick() or "",
        "kind": kind,
    }
    if kind == "choice":  # a text choice, e.g. PNG's "format"
        info["choices"] = list(Gimp.param_spec_choice_get_choice(spec).list_nicks())
        info["default"] = spec.default_value
    elif kind == "text" and spec.default_value is not None:
        info["default"] = spec.default_value
    elif kind == "color":  # GIMP's color arguments may have no default
        default = spec.get_default_value()
        if default is not None:
            info["default"] = color_to_hex(default)
    return info


def describe_procedure(name: str) -> JsonDict:
    """Everything a model needs to call a procedure: what it does and its arguments."""
    procedure = Gimp.get_pdb().lookup_procedure(name)
    blurb = procedure.get_blurb() or ""
    help_text = procedure.get_help() or ""
    if len(help_text) > MAX_HELP_LENGTH:
        help_text = help_text[:MAX_HELP_LENGTH].rstrip() + "..."
    return {
        "name": name,
        "description": blurb,
        "help": help_text,
        "type": procedure.get_proc_type().value_nick,  # internal, plugin or temporary
        "menu": menu_text(procedure),
        "image_types": procedure.get_image_types() or None,  # e.g. "RGB* GRAY*"
        "deprecated": "deprecated" in (blurb + help_text).lower(),
        # run-mode is left out: the bridge always runs procedures without dialogs.
        "arguments": [
            describe_argument(spec) for spec in procedure.get_arguments() if spec.name != "run-mode"
        ],
        "returns": [describe_argument(spec) for spec in procedure.get_return_values()],
    }


def handle_search_procedures(args: JsonDict) -> JsonDict:
    """Find procedures by words, or describe one fully by its exact name. Changes nothing."""
    query = args.get("query")
    if not isinstance(query, str) or not searchable(query).split() or len(query) > MAX_QUERY_LENGTH:
        raise CommandError(
            "InvalidArgument",
            f"'query' must be words, at most {MAX_QUERY_LENGTH} characters",
            'e.g. {"query": "drop shadow"}, or an exact name like "script-fu-drop-shadow"',
        )
    names = visible_procedures()
    if query.strip() in names:
        return {"procedure": describe_procedure(query.strip())}
    words = searchable(query).split()

    in_name, elsewhere = [], []
    for name in names:
        procedure = Gimp.get_pdb().lookup_procedure(name)
        description = procedure.get_blurb() or ""
        menu = menu_text(procedure)
        text = searchable(" ".join([name, description, menu or ""]))
        if all(word in text for word in words):
            found = {"name": name, "description": description, "menu": menu}
            name_has_all = all(word in searchable(name) for word in words)
            (in_name if name_has_all else elsewhere).append(found)
    matches = in_name + elsewhere  # names that say it all first
    result: JsonDict = {
        "query": query,
        "total": len(matches),
        "procedures": matches[:MAX_SEARCH_RESULTS],
    }
    if len(matches) > MAX_SEARCH_RESULTS:
        result["note"] = f"Showing {MAX_SEARCH_RESULTS} of {len(matches)}: add words to narrow it."
    elif not matches:
        result["note"] = (
            "Nothing found: try fewer or other words. GEGL filters (blur, noise, emboss...) "
            "aren't procedures: see apply_filter and describe_filter."
        )
    return result


# Kinds call_procedure takes by id, and where to look the id up.
ITEM_KINDS = ("layer", "drawable", "channel", "item", "path", "layer mask")
# Resources are given by name; the procedure lists every name (for the hint).
RESOURCE_KINDS = {
    "brush": (Gimp.Brush, "gimp-brushes-get-list"),
    "font": (Gimp.Font, "gimp-fonts-get-list"),
    "pattern": (Gimp.Pattern, "gimp-patterns-get-list"),
    "gradient": (Gimp.Gradient, "gimp-gradients-get-list"),
    "palette": (Gimp.Palette, "gimp-palettes-get-list"),
}
UNITS = {
    "pixels": Gimp.Unit.pixel,
    "inches": Gimp.Unit.inch,
    "millimeters": Gimp.Unit.mm,
    "points": Gimp.Unit.point,
    "picas": Gimp.Unit.pica,
    "percent": Gimp.Unit.percent,
}
# A procedure whose name has one of these words writes the files it is given; GIMP
# replaces an existing file without asking (verified), so call_procedure asks first.
WRITING_WORDS = ("export", "save")


def writes_files(name: str) -> bool:
    """True for procedures that save their file arguments (file-png-export, gimp-file-save)."""
    return any(word in name.split("-") for word in WRITING_WORDS)


def wrong_value(spec: GObject.ParamSpec, wanted: str, example: str) -> CommandError:
    """The error for a value of the wrong kind, naming the argument and an example."""
    return CommandError(
        "InvalidArgument",
        f"'{spec.name}' must be {wanted}",
        f'e.g. "{spec.name}": {example}. search_procedures with the exact name lists the arguments.',
    )


def find_item(spec: GObject.ParamSpec, value: object, wanted: GObject.GType) -> Gimp.Item:
    """The layer, channel or path with this id, if it is a `wanted` (else InvalidArgument).

    `wanted` is the argument's type, or for a list argument the type of its items.
    """
    what = OBJECT_KINDS.get(wanted.name, "item")
    if not isinstance(value, int) or isinstance(value, bool):
        raise wrong_value(spec, f"a {what} id", "4")
    item = Gimp.Item.get_by_id(value)
    if item is None or not item.is_valid() or not GObject.type_is_a(item.__gtype__, wanted):
        raise CommandError(
            "InvalidArgument",
            f"'{spec.name}': no {what} with id {value}",
            "get_image_state lists the ids of layers (and groups) in an image.",
        )
    return item


def find_image_by_id(spec: GObject.ParamSpec, value: object) -> Gimp.Image:
    """The open image with this id (else InvalidArgument)."""
    if not isinstance(value, int) or isinstance(value, bool):
        raise wrong_value(spec, "an image id", "1")
    return find_image({"image_id": value})


def checked_number(spec: GObject.ParamSpec, value: object, kind: str) -> float:
    """A number within the argument's range: GIMP silently ignores one outside it."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise wrong_value(spec, f"a {kind}", "1")
    if kind == "integer" and not isinstance(value, int):
        raise wrong_value(spec, "a whole number", "1")
    if not spec.minimum <= value <= spec.maximum:
        raise CommandError(
            "InvalidArgument",
            f"'{spec.name}' must be from {spec.minimum:g} to {spec.maximum:g}, not {value}",
            "GIMP would ignore a value outside the range and keep the old one.",
        )
    return value


def checked_choice(spec: GObject.ParamSpec, value: object) -> str:
    """One of the argument's choice names (enums or text choices); GIMP takes the name."""
    if spec.value_type.is_a(GObject.TYPE_ENUM):
        choices = choice_names(spec)
    else:
        choices = list(Gimp.param_spec_choice_get_choice(spec).list_nicks())
    if value not in choices:
        raise CommandError(
            "InvalidArgument",
            f"'{spec.name}' must be one of: {', '.join(choices)}",
            f'Give the name, e.g. "{spec.name}": "{choices[0]}".',
        )
    return str(value)


def gimp_array(array_type: type, setter: Callable[..., None], values: list) -> object:
    """A GIMP number list (Gimp.DoubleArray, Gimp.Int32Array) for a procedure argument."""
    holder = GObject.Value(array_type)
    setter(holder, values)
    return holder.get_boxed()  # the array itself: a GObject.Value is refused (verified)


def number_list(spec: GObject.ParamSpec, value: object, kind: str) -> object:
    """A list of numbers (or whole numbers) as GIMP's array type."""
    whole = kind == "integers"
    if (
        not isinstance(value, list)
        or not all(isinstance(v, int) if whole else isinstance(v, int | float) for v in value)
        or any(isinstance(v, bool) for v in value)
    ):
        raise wrong_value(spec, f"a list of {'whole ' if whole else ''}numbers", "[10, 10, 50, 50]")
    if whole:
        return gimp_array(Gimp.Int32Array, Gimp.value_set_int32_array, value)
    return gimp_array(Gimp.DoubleArray, Gimp.value_set_double_array, [float(v) for v in value])


def object_list(spec: GObject.ParamSpec, value: object) -> list[GObject.Object]:
    """A list of layer (or image) ids as the objects a list argument takes."""
    if not isinstance(value, list) or not value:
        raise wrong_value(spec, "a list of layer ids", "[4]")
    object_type = Gimp.param_spec_core_object_array_get_object_type(spec)
    if object_type.is_a(Gimp.Image.__gtype__):
        return [find_image_by_id(spec, v) for v in value]
    if not object_type.is_a(Gimp.Item.__gtype__):
        raise CommandError(
            "InvalidArgument",
            f"'{spec.name}' takes a list call_procedure can't build",
            "Use execute_python for this procedure.",
        )
    return [find_item(spec, v, object_type) for v in value]


def procedure_value(
    spec: GObject.ParamSpec, value: object, *, writes: bool, overwrite: bool
) -> object:
    """A model's JSON value for one argument, checked and turned into what GIMP takes."""
    kind = argument_kind(spec)
    if kind in ("number", "integer"):
        return checked_number(spec, value, kind)
    if kind == "boolean":
        if not isinstance(value, bool):
            raise wrong_value(spec, "true or false", "true")
        return value
    if kind == "choice":
        return checked_choice(spec, value)
    if kind == "text":
        if not isinstance(value, str):
            raise wrong_value(spec, "text", '"hello"')
        return value
    if kind == "texts":
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise wrong_value(spec, "a list of texts", '["a", "b"]')
        return value
    if kind == "color":
        if not is_allowed_color(value):
            raise wrong_value(spec, "a hex color", '"#ff6600"')
        return ORIGINAL_COLOR_NEW(value)
    if kind == "image":
        return find_image_by_id(spec, value)
    if kind in ITEM_KINDS:
        return find_item(spec, value, spec.value_type)
    if kind == "drawables":
        return object_list(spec, value)
    if kind in ("numbers", "integers"):
        return number_list(spec, value, kind)
    if kind == "file":
        path = require_path(value, spec.name)
        if writes and path.exists() and not overwrite:
            raise CommandError(
                "FileExists",
                f"{path} already exists",
                "Pick another name, or pass overwrite=true if replacing it is really wanted.",
            )
        return Gio.File.new_for_path(str(path))
    if kind in RESOURCE_KINDS:
        resource_class, list_procedure = RESOURCE_KINDS[kind]
        resource = resource_class.get_by_name(value) if isinstance(value, str) else None
        if resource is None:
            raise CommandError(
                "InvalidArgument",
                f"'{spec.name}': no {kind} named {value!r}",
                f"call_procedure {list_procedure} lists the names.",
            )
        return resource
    if kind == "unit":
        if not isinstance(value, str) or value not in UNITS:
            raise wrong_value(spec, f"one of {', '.join(UNITS)}", '"pixels"')
        return UNITS[value]()
    raise CommandError(  # export options, displays, parasites, raw bytes, ...
        "InvalidArgument",
        f"call_procedure can't set '{spec.name}' ({kind})",
        "Leave it out for its default, or use execute_python for this procedure.",
    )


def reply_value(value: Any) -> object:  # noqa: ANN401  (GIMP classes are untyped stubs)
    """A procedure's return value as JSON: ids for images and layers, names for the rest."""
    if isinstance(value, Gimp.Image | Gimp.Item):
        return value.get_id()
    if isinstance(value, Gimp.Resource | Gimp.Unit):
        return value.get_name()
    if isinstance(value, Gio.File):
        return value.get_path()
    if isinstance(value, Gegl.Color):
        return color_to_hex(value)
    if isinstance(value, Gimp.DoubleArray):  # read through a GValue (get_values fails)
        return list(Gimp.value_get_double_array(GObject.Value(Gimp.DoubleArray, value)))
    if isinstance(value, Gimp.Int32Array):
        return list(Gimp.value_get_int32_array(GObject.Value(Gimp.Int32Array, value)))
    if isinstance(value, GObject.GEnum):
        return value.value_nick
    if isinstance(value, list | tuple):
        return [reply_value(v) for v in value]
    return to_json_value(value)


def touched_image(values: Iterable[Any]) -> Gimp.Image | None:
    """The first image among these values, or the image of the first layer (or path)."""
    for value in values:
        for one in value if isinstance(value, list) else [value]:
            if isinstance(one, Gimp.Image):
                return one
            if isinstance(one, Gimp.Item):
                return one.get_image()
    return None


def handle_call_procedure(args: JsonDict) -> JsonDict:
    """Run one PDB procedure with checked arguments, as one undo step of its image."""
    name = args.get("name")
    if (
        not isinstance(name, str)
        or is_hidden(name)
        or Gimp.get_pdb().lookup_procedure(name) is None
    ):
        raise CommandError(
            "UnknownProcedure",
            f"no procedure named {name!r} can be called",
            'Find one with search_procedures (words, e.g. "drop shadow").',
        )
    given = args.get("args", {})
    if not isinstance(given, dict):
        raise CommandError("InvalidArgument", "'args' must be an object", 'e.g. {"image": 1}')
    procedure = Gimp.get_pdb().lookup_procedure(name)
    specs = {spec.name: spec for spec in procedure.get_arguments()}
    unknown = [key for key in given if key not in specs or key == "run-mode"]
    if unknown:
        names = ", ".join(key for key in specs if key != "run-mode") or "none"
        raise CommandError(
            "InvalidArgument",
            f"{name} has no argument {', '.join(map(repr, unknown))}",
            f"Its arguments: {names}. run-mode is always non-interactive.",
        )
    writes, overwrite = writes_files(name), read_flag(args, "overwrite")
    values = {
        key: procedure_value(specs[key], value, writes=writes, overwrite=overwrite)
        for key, value in given.items()
    }
    config = procedure.create_config()
    if "run-mode" in specs:
        config.set_property("run-mode", Gimp.RunMode.NONINTERACTIVE)  # never a dialog
    for key, value in values.items():
        if isinstance(value, list) and argument_kind(specs[key]) == "drawables":
            config.set_core_object_array(key, value)
        else:
            config.set_property(key, value)

    image = touched_image(values.values())
    with one_undo_step(image) if image is not None else contextlib.nullcontext():
        result = procedure.run(config)
    status = result.index(0)
    if status != Gimp.PDBStatusType.SUCCESS:
        message = result.index(1) if result.length() > 1 else None
        raise CommandError(
            "ProcedureFailed",
            f"{name} failed ({status.value_nick})"
            + (f": {message}" if isinstance(message, str) else ""),
            "search_procedures with the exact name shows its arguments and their ranges.",
        )
    returned = {
        spec.name: result.get_core_object_array(index)  # index() can't read these (verified)
        if argument_kind(spec) == "drawables"
        else result.index(index)
        for index, spec in enumerate(procedure.get_return_values(), start=1)
    }
    if image is None:  # a procedure that made an image (e.g. a file loader): show that
        image = touched_image(returned.values())
    reply: JsonDict = {"name": name, "returned": {k: reply_value(v) for k, v in returned.items()}}
    if image is not None and image.is_valid():
        reply["image_id"] = image.get_id()
    return reply


HANDLERS: dict[str, Callable[[JsonDict], JsonDict]] = {
    "ping": handle_ping,
    "execute_python": handle_execute_python,
    "export_preview": handle_export_preview,
    "get_image_state": handle_get_image_state,
    "create_canvas": handle_create_canvas,
    "draw_shape": handle_draw_shape,
    "fill": handle_fill,
    "draw_gradient": handle_draw_gradient,
    "add_layer": handle_add_layer,
    "update_layer": handle_update_layer,
    "delete_layer": handle_delete_layer,
    "duplicate_layer": handle_duplicate_layer,
    "merge_down": handle_merge_down,
    "adjust_colors": handle_adjust_colors,
    "describe_filter": handle_describe_filter,
    "apply_filter": handle_apply_filter,
    "open_image": handle_open_image,
    "export_image": handle_export_image,
    "select_region": handle_select_region,
    "select_by_color": handle_select_by_color,
    "transform_layer": handle_transform_layer,
    "resize_canvas": handle_resize_canvas,
    "add_text": handle_add_text,
    "make_seamless": handle_make_seamless,
    "generate_texture": handle_generate_texture,
    "generate_map_set": handle_generate_map_set,
    "export_variants": handle_export_variants,
    "save_palette": handle_save_palette,
    "get_palette": handle_get_palette,
    "snap_to_palette": handle_snap_to_palette,
    "checkpoint": handle_checkpoint,
    "restore": handle_restore,
    "search_procedures": handle_search_procedures,
    "call_procedure": handle_call_procedure,
}


# ---------------------------------------------------------------- socket server


class BridgeServer:
    """Accepts connections and answers newline-delimited JSON commands."""

    def __init__(self, host: str, port: int) -> None:
        self.listener = socket.create_server((host, port))  # raises OSError if port is taken
        self.buffers: dict[socket.socket, bytes] = {}  # partial input per connected client
        self.running = True

    def serve_forever(self) -> None:
        """Sleep until a socket has data, handle it, repeat until told to stop."""
        try:
            while self.running:
                watched = [self.listener, *self.buffers]
                readable, _, _ = select.select(watched, [], [])
                for sock in readable:
                    if sock is self.listener:
                        self._accept()
                    else:
                        self._read(sock)
        finally:
            for client in list(self.buffers):
                client.close()
            self.listener.close()

    # Every socket call below catches OSError: a client that hangs up (the server gave up
    # waiting, or was killed) must only end its own connection, never the bridge.

    def _accept(self) -> None:
        try:
            client, _address = self.listener.accept()
        except OSError:
            return  # the client hung up before we got to it
        self.buffers[client] = b""

    def _read(self, client: socket.socket) -> None:
        try:
            data = client.recv(65536)
        except OSError:
            data = b""  # treat a reset connection like a normal disconnect
        if not data:
            self._drop(client)
            return

        # TCP delivers a stream of bytes, not messages: a message can arrive in
        # pieces, or several at once. Newlines mark where each message ends.
        buffer = self.buffers[client] + data
        while b"\n" in buffer:
            line, buffer = buffer.split(b"\n", 1)
            if not self._send(client, self._handle_line(line)):
                return
        if len(buffer) > MAX_REQUEST_BYTES:
            # No newline in sight: refuse, and hang up, since the rest of this line
            # would arrive later and look like a new (broken) request.
            self._send(client, error_response(None, "InvalidRequest", TOO_LONG, REQUEST_FORMAT))
            self._drop(client)
            return
        self.buffers[client] = buffer

    def _send(self, client: socket.socket, response: JsonDict) -> bool:
        """Send one reply; False (and the client dropped) if it has hung up."""
        try:
            client.sendall(json.dumps(response).encode() + b"\n")
        except OSError:
            self._drop(client)
            return False
        return True

    def _drop(self, client: socket.socket) -> None:
        """Forget a client and close its connection."""
        self.buffers.pop(client, None)
        client.close()

    def _handle_line(self, line: bytes) -> JsonDict:
        """Turn one request line into one response. Never raises."""
        request_id = None
        try:
            request = read_request(line)
            request_id = request.get("id")
            command, args = request_parts(request)

            if command == "stop":  # controls the bridge itself, not GIMP
                self.running = False
                result: JsonDict = {"stopped": True}
            elif command in HANDLERS:
                result = HANDLERS[command](args)
            else:
                return error_response(
                    request_id,
                    "UnknownCommand",
                    f"unknown command {command!r}",
                    f"known commands: {', '.join([*HANDLERS, 'stop'])}",
                )
        except CommandError as error:  # an expected failure, with advice for the model
            return error_response(request_id, error.error_type, str(error), error.hint)
        except Exception as error:  # report every other failure; never crash the bridge
            return error_response(
                request_id, type(error).__name__, str(error), UNEXPECTED_ERROR_HINT
            )
        return {"id": request_id, "ok": True, "result": result}


REQUEST_FORMAT = 'One JSON object per line: {"id": "a1", "cmd": "ping", "args": {}}.'
MAX_REQUEST_BYTES = 16 * 1024 * 1024  # one request line; real ones are kilobytes
TOO_LONG = f"a request line is longer than {MAX_REQUEST_BYTES} bytes (no newline found)"
UNEXPECTED_ERROR_HINT = (
    "Something unexpected went wrong inside GIMP (maybe a bug in the bridge). "
    "Call get_image_state to see how the image is now before trying again."
)


def read_request(line: bytes) -> JsonDict:
    """One request line as a JSON object, or InvalidRequest."""
    try:
        request = json.loads(line)
    except ValueError as error:  # not JSON, or not UTF-8
        raise CommandError(
            "InvalidRequest", f"the request is not JSON ({error})", REQUEST_FORMAT
        ) from error
    if not isinstance(request, dict):
        raise CommandError("InvalidRequest", "the request must be a JSON object", REQUEST_FORMAT)
    return request


def request_parts(request: JsonDict) -> tuple[str, JsonDict]:
    """The command name and its arguments, or InvalidRequest."""
    command, args = request.get("cmd"), request.get("args", {})
    if not isinstance(command, str) or not command:
        raise CommandError("InvalidRequest", 'the request has no "cmd" text', REQUEST_FORMAT)
    if not isinstance(args, dict):
        raise CommandError("InvalidRequest", '"args" must be a JSON object', REQUEST_FORMAT)
    return command, args


def error_response(request_id: object, error_type: str, message: str, hint: str) -> JsonDict:
    """Build the standard error reply (see docs/ARCHITECTURE.md): every error has a hint."""
    error: JsonDict = {"type": error_type, "message": message, "hint": hint}
    return {"id": request_id, "ok": False, "error": error}


# ---------------------------------------------------------------- settings
# A small JSON file in GIMP's user settings folder, e.g. %APPDATA%\GIMP\3.2\.
# Missing or unreadable file = defaults (autostart off).


def settings_path() -> Path:
    """Where the settings file lives."""
    return Path(Gimp.directory()) / SETTINGS_FILE_NAME


def load_settings() -> JsonDict:
    """Read the settings, or return {} if there's no usable file yet."""
    try:
        settings = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return settings if isinstance(settings, dict) else {}


def save_settings(settings: JsonDict) -> None:
    """Write the settings file (raises OSError if it can't)."""
    settings_path().write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- GIMP plug-in


def success(procedure: Gimp.Procedure) -> Gimp.ValueArray:
    """The return value for "it worked"."""
    return procedure.new_return_values(Gimp.PDBStatusType.SUCCESS, GLib.Error())


def failure(procedure: Gimp.Procedure, message: str) -> Gimp.ValueArray:
    """Show `message` in GIMP and return it as an error."""
    Gimp.message(message)
    return procedure.new_return_values(Gimp.PDBStatusType.EXECUTION_ERROR, GLib.Error(message))


def run_bridge(procedure: Gimp.Procedure, quiet_if_busy: bool) -> Gimp.ValueArray:
    """Listen on HOST:PORT until a "stop" command arrives (or GIMP quits)."""
    try:
        server = BridgeServer(HOST, PORT)
    except OSError as error:
        if quiet_if_busy:  # autostart: a bridge is probably running already; don't nag
            return success(procedure)
        return failure(
            procedure,
            f"GIMP MCP bridge could not listen on {HOST}:{PORT} (already running?)\n{error}",
        )

    # A plug-in must start GEGL itself before asking it about operations: without this,
    # Gegl.Operation.list_properties lists no settings at all (found end to end).
    Gegl.init(None)
    # Checkpoints last only while the bridge runs. Clear at start too: when GIMP quits,
    # it ends this process without running the cleanup after serve_forever (verified).
    clear_checkpoints()
    Gimp.message(f"GIMP MCP bridge listening on {HOST}:{PORT}")
    try:
        server.serve_forever()
    finally:
        clear_checkpoints()
    Gimp.message("GIMP MCP bridge stopped")
    return success(procedure)


def start_bridge(
    procedure: Gimp.Procedure, config: Gimp.ProcedureConfig, data: object
) -> Gimp.ValueArray:
    """Menu "Start Bridge": run the bridge now."""
    return run_bridge(procedure, quiet_if_busy=False)


def autostart_bridge(
    procedure: Gimp.Procedure, config: Gimp.ProcedureConfig, data: object
) -> Gimp.ValueArray:
    """Run by GIMP at every launch; starts the bridge only if autostart is turned on."""
    procedure.persistent_ready()  # tell GIMP we're up first, or its startup waits forever
    if not load_settings().get("autostart", False):
        return success(procedure)  # autostart is off: do nothing
    return run_bridge(procedure, quiet_if_busy=True)


def toggle_autostart(
    procedure: Gimp.Procedure, config: Gimp.ProcedureConfig, data: object
) -> Gimp.ValueArray:
    """Menu "Toggle Bridge Autostart": flip the setting and say what it is now."""
    settings = load_settings()
    settings["autostart"] = not settings.get("autostart", False)
    try:
        save_settings(settings)
    except OSError as error:
        return failure(procedure, f"Could not save {settings_path()}: {error}")

    if settings["autostart"]:
        Gimp.message(
            "GIMP MCP bridge autostart is ON: the bridge starts whenever GIMP launches."
            " Use Start Bridge to start it now."
        )
    else:
        Gimp.message("GIMP MCP bridge autostart is OFF. Use Start Bridge when you need it.")
    return success(procedure)


class GimpMcpBridge(Gimp.PlugIn):
    """The plug-in GIMP loads. GIMP calls the do_* methods to learn what it offers."""

    def do_set_i18n(self, name: str) -> tuple[bool, str | None, str | None]:
        """Turn off translations; this plug-in is English-only for now."""
        return False, None, None

    def do_query_procedures(self) -> list[str]:
        """List the names of the commands (procedures) this plug-in provides."""
        return [START_PROCEDURE, TOGGLE_PROCEDURE, AUTOSTART_PROCEDURE]

    def do_create_procedure(self, name: str) -> Gimp.Procedure | None:
        """Describe one command: what runs, its menu entry, and its arguments."""
        if name == START_PROCEDURE:
            return self._menu_procedure(
                name,
                start_bridge,
                "Start _Bridge",
                "Start the GIMP MCP bridge",
                f"Listens on {HOST}:{PORT} for commands from the GIMP MCP server.",
            )
        if name == TOGGLE_PROCEDURE:
            return self._menu_procedure(
                name,
                toggle_autostart,
                "Toggle Bridge _Autostart",
                "Turn GIMP MCP bridge autostart on or off",
                "When on, the bridge starts by itself every time GIMP launches.",
            )
        if name == AUTOSTART_PROCEDURE:
            # PERSISTENT with no arguments = GIMP starts it at every launch (see GIMP_API.md).
            procedure = Gimp.Procedure.new(
                self, name, Gimp.PDBProcType.PERSISTENT, autostart_bridge, None
            )
            procedure.set_documentation(
                "Start the GIMP MCP bridge at launch if autostart is on",
                "Run by GIMP itself; turn it on with Toggle Bridge Autostart.",
                name,
            )
            procedure.set_attribution("GIMP MCP", "GIMP MCP", "2026")
            return procedure
        return None

    def _menu_procedure(
        self, name: str, run: Callable[..., Gimp.ValueArray], label: str, blurb: str, help_text: str
    ) -> Gimp.Procedure:
        """Build a command shown under Filters → Development → MCP."""
        procedure = Gimp.Procedure.new(self, name, Gimp.PDBProcType.PLUGIN, run, None)
        procedure.set_menu_label(label)
        procedure.add_menu_path("<Image>/Filters/Development/MCP")
        # Clickable whether or not an image is open (by default it needs one).
        procedure.set_sensitivity_mask(
            Gimp.ProcedureSensitivityMask.NO_IMAGE
            | Gimp.ProcedureSensitivityMask.NO_DRAWABLES
            | Gimp.ProcedureSensitivityMask.DRAWABLE
            | Gimp.ProcedureSensitivityMask.DRAWABLES
        )
        procedure.set_documentation(blurb, help_text, name)
        procedure.set_attribution("GIMP MCP", "GIMP MCP", "2026")
        # Every menu command must take "run-mode" first: it tells the command
        # whether a person clicked it (interactive) or a script called it.
        procedure.add_enum_argument(
            "run-mode",
            "Run mode",
            "The run mode",
            Gimp.RunMode,
            Gimp.RunMode.INTERACTIVE,
            GObject.ParamFlags.READWRITE,
        )
        return procedure


if __name__ == "__main__":
    Gimp.main(GimpMcpBridge.__gtype__, sys.argv)
