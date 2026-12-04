"""A layer's look: adjust_colors, describe_filter, apply_filter (GEGL filters)."""

from typing import Any

import gi

from mcp_bridge.common import (
    CommandError,
    JsonDict,
    changed_layer,
    color_to_hex,
    find_layer,
    int_between,
    is_hex_color,
    is_point,
    one_undo_step,
    read_flag,
    read_number,
    require_canvas_sized,
    require_choice,
    selection_box,
)

# Pick which versions of GIMP's libraries to load *before* importing them.
gi.require_version("Gimp", "3.0")
gi.require_version("Gegl", "0.4")
gi.require_version("Babl", "0.1")
from gi.repository import Gegl, Gimp, GObject  # noqa: E402  (after require_version)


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
        given["posterize"] = int_between(
            posterize, "posterize", fewest, most, example=4, unit=" levels"
        )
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
