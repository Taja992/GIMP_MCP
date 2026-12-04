"""Brand palettes: save_palette, get_palette, snap_to_palette."""

import collections

import gi

from mcp_bridge.adjust import write_to_shadow
from mcp_bridge.common import (
    MAX_NAME_LENGTH,
    CommandError,
    JsonDict,
    changed_layer,
    close_names,
    color_to_hex,
    find_image,
    find_layer,
    int_between,
    is_hex_color,
    is_vector_shape,
    one_undo_step,
    read_flag,
    selection_box,
    set_vector_style,
    user_context_kept,
)
from mcp_bridge.image import image_with_only

# Pick which versions of GIMP's libraries to load *before* importing them.
gi.require_version("Gimp", "3.0")
gi.require_version("Gegl", "0.4")
gi.require_version("Babl", "0.1")
from gi.repository import Gegl, Gimp  # noqa: E402  (after require_version)

DEFAULT_PICK_COUNT = 5  # colors picked from an image (server: same)
MAX_PICK_COUNT = 32
MAX_PALETTE_COLORS = 256
PICK_SAMPLE_SIZE = 512  # px; bigger images are sampled at this size (nearest neighbour)


def find_palette(name: object) -> Gimp.Palette:
    """GIMP's palette with this exact name, or InvalidArgument listing close (or all) names."""
    palette = Gimp.Palette.get_by_name(name) if isinstance(name, str) and name else None
    if palette is None:
        names = [p.get_name() for p in Gimp.palettes_get_list("")]
        close = close_names(name, names)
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
    count = int_between(
        args.get("count", DEFAULT_PICK_COUNT), "count", 1, MAX_PICK_COUNT, example=5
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
    if existing is not None and not read_flag(args, "overwrite"):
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
