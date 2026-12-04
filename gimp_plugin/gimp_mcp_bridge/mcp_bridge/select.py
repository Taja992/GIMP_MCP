"""Selections: select_region, select_by_color."""

import gi

from mcp_bridge.common import (
    CommandError,
    JsonDict,
    find_image,
    find_layer,
    int_between,
    one_undo_step,
    optional_hex,
    require_choice,
    require_int,
    require_size,
    selection_box,
    user_context_kept,
)

# Pick which versions of GIMP's libraries to load *before* importing them.
gi.require_version("Gimp", "3.0")
gi.require_version("Gegl", "0.4")
gi.require_version("Babl", "0.1")
from gi.repository import Gegl, Gimp  # noqa: E402  (after require_version)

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
    color = optional_hex(args, "color")
    has_point = args.get("x") is not None or args.get("y") is not None
    if (color is None) == (not has_point):
        raise CommandError(
            "InvalidArgument",
            "give either 'color' (every pixel of that color) or 'x' and 'y' (the connected"
            " area around that point, like the magic wand), not both or neither",
            'e.g. {"color": "#ffffff"} or {"x": 5, "y": 5}',
        )
    threshold = int_between(args.get("threshold", 15), "threshold", 0, MAX_THRESHOLD, example=15)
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
