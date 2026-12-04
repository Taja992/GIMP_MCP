"""Repeating textures: make_seamless, generate_texture, generate_map_set."""

import gi

from mcp_bridge.adjust import (
    GENERATORS,
    filter_settings,
    merge_gimp_filter,
    paintable_layer,
    read_filter_settings,
)
from mcp_bridge.common import (
    CommandError,
    JsonDict,
    changed_layer,
    new_layer,
    one_undo_step,
    read_flag,
    read_number,
    require_canvas_sized,
    require_choice,
    selection_box,
    selection_kept,
    user_context_kept,
)
from mcp_bridge.draw import paint_target, read_gradient_colors, temporary_gradient

# Pick which versions of GIMP's libraries to load *before* importing them.
gi.require_version("Gimp", "3.0")
gi.require_version("Gegl", "0.4")
gi.require_version("Babl", "0.1")
from gi.repository import Gegl, Gimp  # noqa: E402  (after require_version)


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
