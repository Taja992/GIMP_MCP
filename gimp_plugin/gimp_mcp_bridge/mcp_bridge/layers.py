"""Layers: add, update, delete, duplicate, merge down, transform."""

import math
from collections.abc import Callable

import gi

from mcp_bridge.common import (
    CommandError,
    JsonDict,
    changed_layer,
    find_image,
    find_layer,
    is_hex_color,
    is_see_through,
    is_vector_shape,
    new_layer,
    one_undo_step,
    optional_hex,
    read_name,
    read_number,
    read_stroke_width,
    require_choice,
    require_int,
    require_size,
    selection_kept,
    set_vector_style,
    use_paint_color,
    user_context_kept,
)

# Pick which versions of GIMP's libraries to load *before* importing them.
gi.require_version("Gimp", "3.0")
gi.require_version("Gegl", "0.4")
gi.require_version("Babl", "0.1")
from gi.repository import Gimp  # noqa: E402  (after require_version)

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
    fill = optional_hex(args, "fill_color")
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
    if (opacity := read_number(args, "opacity", 0, 100)) is not None:
        changes["opacity"] = opacity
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
        style["stroke_width"] = read_stroke_width(args)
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
