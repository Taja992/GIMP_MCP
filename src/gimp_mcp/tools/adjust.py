"""Tools that change how a layer looks: adjust_colors, describe_filter, apply_filter."""

from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, Image
from pydantic import Field

from gimp_mcp.app import AppContext, JsonDict, call_bridge, given_args, server
from gimp_mcp.tools.look import run_and_show
from gimp_mcp.tools.texture import Generator

# The GEGL filters apply_filter offers (names without "gegl:"; the bridge's FILTERS must
# match, guard in tests/test_adjust.py).
Filter = Literal[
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
]
LayerId = Annotated[int, Field(description="The layer to change (ids from get_image_state).")]
Amount = Annotated[float | None, Field(ge=-100, le=100)]  # the simple -100..100 scale
Percent = Annotated[float | None, Field(ge=0, le=100)]
CurvePoint = Annotated[list[float], Field(min_length=2, max_length=2)]  # [input, output]


@server.tool()
async def adjust_colors(
    ctx: Context[AppContext],
    layer_id: LayerId,
    brightness: Amount = None,
    contrast: Amount = None,
    hue: Annotated[float | None, Field(ge=-180, le=180, description="Degrees.")] = None,
    saturation: Amount = None,
    lightness: Amount = None,
    desaturate: Annotated[bool | None, Field(description="Make it gray.")] = None,
    invert: Annotated[bool | None, Field(description="Like a photo negative.")] = None,
    black_point: Annotated[Percent, Field(description="Levels: input that becomes black.")] = None,
    white_point: Annotated[Percent, Field(description="Levels: input that becomes white.")] = None,
    midtones: Annotated[Amount, Field(description="Levels: >0 brightens midtones.")] = None,
    auto_stretch: Annotated[bool | None, Field(description="Stretch to full contrast.")] = None,
    curve: Annotated[
        list[CurvePoint] | None,
        Field(
            min_length=2,
            description="[input, output] points 0-100, e.g. [[0,0],[50,65],[100,100]].",
        ),
    ] = None,
    colorize_hue: Annotated[
        float | None, Field(ge=0, le=360, description="Tint everything this hue (degrees).")
    ] = None,
    colorize_saturation: Annotated[
        Percent, Field(description="Tint strength (default 50).")
    ] = None,
    posterize: Annotated[int | None, Field(ge=2, le=255, description="Number of levels.")] = None,
    threshold: Annotated[Percent, Field(description="Pure black/white at this level.")] = None,
    shadows: Annotated[Amount, Field(description=">0 lifts dark areas.")] = None,
    highlights: Annotated[Amount, Field(description="<0 tames bright areas.")] = None,
    cyan_red: Annotated[Amount, Field(description=">0 redder (warmer).")] = None,
    magenta_green: Annotated[Amount, Field(description=">0 greener.")] = None,
    yellow_blue: Annotated[Amount, Field(description=">0 bluer (cooler).")] = None,
    equalize: Annotated[bool | None, Field(description="Spread the brightness evenly.")] = None,
) -> list[Image | str] | JsonDict:
    """Adjust one layer's colors; give only the adjustments you want, several at once.

    Amounts use one scale, -100 to 100 (0 = no change), except hue (degrees),
    the levels points and threshold (0-100) and posterize (levels). Only the
    selection changes if there is one. They are applied in a fixed order:
    auto_stretch, equalize, levels, curve, brightness/contrast,
    shadows/highlights, hue/saturation/lightness, color balance, colorize,
    desaturate, invert, posterize, threshold. One call = one undo step.

    Example (a warmer, punchier photo): adjust_colors(layer_id=2, contrast=15,
    saturation=20, cyan_red=10, yellow_blue=-10)

    Replies with a small picture plus JSON text: {"ok": true, "result":
    {"image_id", "layer_id", "layer_name", "x", "y", "width", "height",
    "applied" (the names used), "selection" (or null = whole layer)}}.
    """
    args = given_args(
        layer_id=layer_id,
        brightness=brightness,
        contrast=contrast,
        hue=hue,
        saturation=saturation,
        lightness=lightness,
        desaturate=desaturate,
        invert=invert,
        black_point=black_point,
        white_point=white_point,
        midtones=midtones,
        auto_stretch=auto_stretch,
        curve=curve,
        colorize_hue=colorize_hue,
        colorize_saturation=colorize_saturation,
        posterize=posterize,
        threshold=threshold,
        shadows=shadows,
        highlights=highlights,
        cyan_red=cyan_red,
        magenta_green=magenta_green,
        yellow_blue=yellow_blue,
        equalize=equalize,
    )
    return await run_and_show(ctx, "adjust_colors", args)


@server.tool()
async def describe_filter(ctx: Context[AppContext], filter: Filter | Generator) -> JsonDict:
    """List a filter's settings, to use their real names in apply_filter. Changes nothing.

    Also takes generate_texture's kinds (noise-solid, cell-noise, maze, ...).

    Each setting: name, description, kind (number, integer, boolean, choice,
    color), default, min/max (null = no limit) or choices.

    Example: describe_filter(filter="ripple") -> settings amplitude, period,
    angle, wave-type (choices "sine", "triangle"), ...
    """
    return await call_bridge(ctx, "describe_filter", {"filter": filter})


@server.tool()
async def apply_filter(
    ctx: Context[AppContext],
    layer_id: LayerId,
    filter: Filter,
    settings: Annotated[
        dict[str, Any] | None,
        Field(description="GEGL setting names -> values (describe_filter lists them)."),
    ] = None,
    wrap_edges: Annotated[
        bool | None,
        Field(description="For repeating textures: the filter wraps around the edges."),
    ] = None,
) -> list[Image | str] | JsonDict:
    """Apply a filter to one layer, baked into its pixels (inside the selection if any).

    Filters: blur and sharpen (gaussian-blur, motion-blur-linear,
    motion-blur-zoom, unsharp-mask, pixelize), noise and texture (noise-rgb,
    noise-spread, emboss, edge-sobel), distort (ripple, waves, whirl-pinch,
    lens-distortion), artistic and light (cartoon, oilify, mosaic, dropshadow,
    vignette, softglow). settings use GEGL's own names; leave them out for
    GIMP's defaults, and call describe_filter to see names, ranges and choices.
    A wrong name is refused with the list of valid ones. One undo step.

    wrap_edges=true is for textures that repeat (e.g. in Blender): the filter
    treats the right edge as touching the left and the bottom the top, so no
    seam appears (a normal blur leaves one). The layer must cover the whole
    canvas. Not for the centered filters (motion-blur-zoom, waves, whirl-pinch,
    lens-distortion, vignette). pixelize and mosaic tile cleanly only when
    their block size divides the layer size.

    Examples:
        apply_filter(layer_id=3, filter="gaussian-blur",
        settings={"std-dev-x": 4, "std-dev-y": 4})
        apply_filter(layer_id=2, filter="oilify", wrap_edges=true)
        apply_filter(layer_id=5, filter="dropshadow",
        settings={"x": 6, "y": 6, "radius": 8, "color": "#000000"})

    Replies with a small picture plus JSON text: {"ok": true, "result":
    {"image_id", "layer_id", "layer_name", "x", "y", "width", "height",
    "filter", "settings", "wrap_edges", "selection" (or null = whole layer)}}.
    """
    args = given_args(layer_id=layer_id, filter=filter, settings=settings, wrap_edges=wrap_edges)
    return await run_and_show(ctx, "apply_filter", args)
