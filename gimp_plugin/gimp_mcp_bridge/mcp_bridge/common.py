"""What every command shares: errors, argument checks, colors, finding things.

Also undo steps, keeping the user's colors and selection, and the reply for a
changed layer. HOST/PORT and the versions live here too: every module may need them.
"""

import contextlib
import difflib
import re
from collections.abc import Generator
from pathlib import Path
from typing import Any, TypeGuard

import gi

# Pick which versions of GIMP's libraries to load *before* importing them.
gi.require_version("Gimp", "3.0")
gi.require_version("Gegl", "0.4")
gi.require_version("Babl", "0.1")
from gi.repository import Babl, Gegl, Gimp  # noqa: E402  (after require_version)

HOST = "127.0.0.1"  # this computer only; never reachable from the network
PORT = 10008

# Reported by "ping" so the server can tell if this plug-in is out of date.
BRIDGE_VERSION = "0.1.0"  # must equal the version in pyproject.toml (a test checks)
PROTOCOL_VERSION = 25  # bump when commands or their arguments change (server checks)

JsonDict = dict[str, Any]


# Each handler takes the request's "args" and returns the "result" dict.
# To report an expected failure with advice, raise CommandError.


class CommandError(Exception):
    """A command failed in a way we can explain; becomes an error reply with a hint."""

    def __init__(self, error_type: str, message: str, hint: str) -> None:  # hint required
        super().__init__(message)
        self.error_type = error_type
        self.hint = hint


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


def require_int(value: object, name: str, example: int) -> int:
    """Return `value` if it's a whole number, or raise an InvalidArgument error for `name`."""
    if not isinstance(value, int) or isinstance(value, bool):  # bool is a kind of int
        raise CommandError(
            "InvalidArgument", f"'{name}' must be an integer", f'e.g. {{"{name}": {example}}}'
        )
    return value


def int_between(
    value: object, name: str, low: int, high: int, *, example: int, unit: str = ""
) -> int:
    """`value` as a whole number from low to high, or InvalidArgument for `name`.

    unit is said after the range, e.g. " pixels": "'width' must be from 1 to 8192 pixels".
    """
    number = require_int(value, name, example=example)
    if not low <= number <= high:
        raise CommandError(
            "InvalidArgument",
            f"'{name}' must be from {low} to {high}{unit}, not {number}",
            f'e.g. {{"{name}": {example}}}',
        )
    return number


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


def top_layers(image: Gimp.Image) -> list[JsonDict]:
    """The image's top-level layers, top first, as {"layer_id", "name"} (a group counts once)."""
    return [{"layer_id": layer.get_id(), "name": layer.get_name()} for layer in image.get_layers()]


# The server adds this argument (app.py, same name, guarded) to a changing command that
# names layers but no image: the image the model is working on.
WORKING_IMAGE_ARG = "working_image_id"
MAX_LISTED_LAYERS = 10  # layers named in a WrongImage hint; get_image_state lists all


def check_working_image(args: JsonDict) -> None:
    """Refuse a layer from another image than the one the model is working on.

    Small models guess layer ids, and a guess that exists in another open image would
    change that image without a word. Runs for every command before its handler, and
    takes working_image_id out of args, so handlers never see it.

    Raises:
        CommandError: WrongImage, with the working image's layer ids as the hint.
    """
    working_id = args.pop(WORKING_IMAGE_ARG, None)
    if working_id is None:
        return
    working = Gimp.Image.get_by_id(require_int(working_id, WORKING_IMAGE_ARG, example=1))
    if working is None or not working.is_valid():
        return  # the working image was closed: nothing to compare with
    for name, value in args.items():
        if name.endswith("layer_id"):
            image = find_layer(value).get_image()
            if image.get_id() != working.get_id():
                raise wrong_image(f"{name} {value}", image, working)


def wrong_image(what: str, image: Gimp.Image, working: Gimp.Image) -> CommandError:
    """The WrongImage error: where the layer really is, and the working image's layers."""
    layers = top_layers(working)
    listed = ", ".join(
        f'{layer["layer_id"]} "{layer["name"]}"' for layer in layers[:MAX_LISTED_LAYERS]
    )
    if len(layers) > MAX_LISTED_LAYERS:
        listed += f" and {len(layers) - MAX_LISTED_LAYERS} more"
    other = image.get_id()
    return CommandError(
        "WrongImage",
        f"{what} is in image {other} ({image.get_name()}), not in image {working.get_id()} "
        f"({working.get_name()}), the one you are working on",
        f"Layers of image {working.get_id()}: {listed or 'none'}. To change image {other} "
        f"instead, call get_image_state with image_id={other} first.",
    )


MAX_CANVAS_SIZE = (
    8192  # px per side; big enough for 8K Blender textures (server has the same limit)
)


def require_size(value: object, name: str) -> int:
    """Return `value` if it's a whole number from 1 to MAX_CANVAS_SIZE, else raise InvalidArgument."""
    return int_between(value, name, 1, MAX_CANVAS_SIZE, example=512, unit=" pixels")


def read_stroke_width(args: JsonDict, default: int = 2) -> int:
    """args["stroke_width"]: 1 to MAX_STROKE_WIDTH pixels; left out = `default`."""
    width = args.get("stroke_width", default)
    return int_between(width, "stroke_width", 1, MAX_STROKE_WIDTH, example=4, unit=" pixels")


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


def is_see_through(color: str) -> bool:
    """True for a hex color with a see-through part ('#rrggbbaa' with aa below ff)."""
    return len(color) == 9 and color[7:].lower() != "ff"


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


def close_names(wanted: object, names: list[str]) -> list[str]:
    """The `names` that look like `wanted`: those containing it first, then near misses.

    GIMP's own list filters only find names containing the text; difflib also
    catches typos ("Suny" -> "Sunny"), so the model gets a short list.
    """
    if not isinstance(wanted, str) or not wanted.strip():
        return []
    lowered = wanted.strip().lower()
    close = [n for n in names if lowered in n.lower()]
    return close + [n for n in difflib.get_close_matches(wanted, names, n=5) if n not in close]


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
