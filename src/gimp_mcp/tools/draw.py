"""Tools that add things to an image: draw_shape, fill, draw_gradient and add_text."""

from typing import Annotated, Literal

from mcp.server.mcpserver import Context, Image
from pydantic import Field

from gimp_mcp.app import (
    COLOR_OR_TRANSPARENT_PATTERN,
    MAX_NAME_LENGTH,
    AppContext,
    HexColor,
    JsonDict,
    LayerName,
    error_result,
    given_args,
    server,
)
from gimp_mcp.geometry import smooth_controls
from gimp_mcp.tools.image import MAX_CANVAS_SIZE
from gimp_mcp.tools.look import run_and_show

MAX_STROKE_WIDTH = 500  # px (the bridge checks the same limit)
Point = Annotated[list[float], Field(min_length=2, max_length=2)]  # [x, y]


@server.tool()
async def draw_shape(
    ctx: Context[AppContext],
    shape: Literal["rectangle", "ellipse", "line", "polygon", "curve", "closed_curve"],
    x: Annotated[
        int | None, Field(description="Left edge of the box (rectangle, ellipse).")
    ] = None,
    y: Annotated[int | None, Field(description="Top edge of the box (rectangle, ellipse).")] = None,
    width: Annotated[
        int | None, Field(ge=1, le=MAX_CANVAS_SIZE, description="Box width (rectangle, ellipse).")
    ] = None,
    height: Annotated[
        int | None, Field(ge=1, le=MAX_CANVAS_SIZE, description="Box height (rectangle, ellipse).")
    ] = None,
    points: Annotated[
        list[Point] | None,
        Field(
            min_length=2,
            description="[[x, y], ...]: line (2+), polygon, curve, closed_curve (3+).",
        ),
    ] = None,
    fill_color: Annotated[
        HexColor | None, Field(description='Inside color, e.g. "#ffcc00".')
    ] = None,
    stroke_color: Annotated[HexColor | None, Field(description="Outline color.")] = None,
    stroke_width: Annotated[
        int, Field(ge=1, le=MAX_STROKE_WIDTH, description="Outline width in pixels.")
    ] = 2,
    name: Annotated[
        str | None,
        Field(
            min_length=1,
            max_length=MAX_NAME_LENGTH,
            description='Name for the new layer, e.g. "left eye".',
        ),
    ] = None,
    layer_id: Annotated[
        int | None, Field(description="Draw on this layer instead of a new one.")
    ] = None,
    image_id: Annotated[
        int | None, Field(description="Image for the new layer. Leave out for the newest.")
    ] = None,
    vector: Annotated[
        bool,
        Field(description="Make an editable vector shape (for logos) instead of pixels."),
    ] = False,
) -> list[Image | str] | JsonDict:
    """Draw a rectangle, ellipse, line, polygon or smooth curve, filled and/or outlined.

    Each shape gets its own new layer at the top (named `name`), so it can be
    fixed alone; layer_id draws on an existing layer instead. Pixels from the
    image's top-left; hex colors.

    rectangle/ellipse: x, y is the TOP-LEFT corner of the box, not the center.
    To center a w x h shape on a W x H image: x = (W - w) / 2, y = (H - h) / 2.
    The outline stays inside the box.
    line/polygon: straight segments through the points in order; a line needs
    stroke_color (no fill), a polygon closes. curve/closed_curve: one smooth
    curve through the points (closed_curve loops and can be filled). A smile:
    a curve through the left corner, lowest middle and right corner; 5 points
    make it rounder.

    vector=true (logos): an editable GIMP vector layer that stays sharp when
    scaled and is a real path in .svg. New layer only, solid colors (fade with
    update_layer opacity). Painting or filtering it later turns it into pixels
    (the reply's "note" says so).

    Example (a yellow circle of 200 px with a black outline, centered on 512 x 512):
        draw_shape(shape="ellipse", x=156, y=156, width=200, height=200,
                   fill_color="#ffcc00", stroke_color="#000000", stroke_width=4,
                   name="face")
    Example (a smile on that face):
        draw_shape(shape="curve", points=[[200, 270], [256, 300], [312, 270]],
                   stroke_color="#000000", stroke_width=6, name="mouth")

    Replies with a small picture and JSON with the new layer_id.
    """
    # Only what the model gave: the bridge checks which arguments fit which shape.
    args = given_args(
        shape=shape,
        x=x,
        y=y,
        width=width,
        height=height,
        points=points,
        fill_color=fill_color,
        stroke_color=stroke_color,
        stroke_width=stroke_width,
        name=name,
        layer_id=layer_id,
        image_id=image_id,
    )
    if vector:  # only sent when asked for, so plain shapes send what they always did
        args["vector"] = True
    if shape in ("curve", "closed_curve") and points is not None:
        # GIMP draws curves from control points; work out the smooth handles here.
        args["controls"] = smooth_controls(points, closed=shape == "closed_curve")
    return await run_and_show(ctx, "draw_shape", args, placed=True)


@server.tool()
async def fill(
    ctx: Context[AppContext],
    color: Annotated[
        str | None,
        Field(
            pattern=COLOR_OR_TRANSPARENT_PATTERN,
            description='Hex color, e.g. "#3366ff" ("#3366ff80" = half see-through), '
            'or "transparent" to erase (needs layer_id).',
        ),
    ] = None,
    pattern: Annotated[
        str | None,
        Field(
            min_length=1, description='One of GIMP\'s patterns instead of a color, e.g. "Bricks".'
        ),
    ] = None,
    layer_id: Annotated[
        int | None, Field(description="Fill this layer instead of a new one.")
    ] = None,
    name: Annotated[
        str | None,
        Field(
            min_length=1,
            max_length=MAX_NAME_LENGTH,
            description='Name for the new layer, e.g. "sky".',
        ),
    ] = None,
    image_id: Annotated[
        int | None, Field(description="Image for the new layer. Leave out for the newest.")
    ] = None,
) -> list[Image | str] | JsonDict:
    """Fill the current selection with a color or a pattern; nothing selected: the whole layer.

    Give color or pattern, not both. Without layer_id the fill goes on a new
    layer at the top (named `name`). color "transparent" erases the selection
    from layer_id (a see-through hole).

    pattern: GIMP's patterns, e.g. Bricks, Wood, Stone, Marble #1, Leather,
    Paper, Tree Bark (a wrong name lists close ones). It repeats from the
    layer's top-left at its own size ("pattern_size"); as a texture it repeats
    evenly only when that size divides the canvas ("repeats_evenly").

    Examples:
        a sky band: select_region(shape="rectangle", x=0, y=0, width=512, height=200),
        then fill(color="#87ceeb", name="sky")
        a brick wall: create_canvas(width=384, height=384), then fill(pattern="Bricks")

    Replies with a small picture and JSON with the layer_id and the filled "selection".
    """
    if (color is None) == (pattern is None):
        return error_result(
            "InvalidArgument",
            "give either color or pattern (one of them)",
            'e.g. fill(color="#ff8800") or fill(pattern="Bricks")',
        )
    args = given_args(color=color, pattern=pattern, layer_id=layer_id, name=name, image_id=image_id)
    return await run_and_show(ctx, "fill", args, texture=pattern is not None)


# GIMP's gradient shapes (Gimp.GradientType names on 3.2.6; the bridge checks them too).
GradientShape = Literal[
    "linear",
    "bilinear",
    "radial",
    "square",
    "conical-symmetric",
    "conical-asymmetric",
    "shapeburst-angular",
    "shapeburst-spherical",
    "shapeburst-dimpled",
    "spiral-clockwise",
    "spiral-anticlockwise",
]
MAX_GRADIENT_COLORS = 16  # the bridge checks the same limit


@server.tool()
async def draw_gradient(
    ctx: Context[AppContext],
    colors: Annotated[
        list[HexColor],
        Field(
            min_length=2,
            max_length=MAX_GRADIENT_COLORS,
            description='2 or more hex colors, evenly spaced, e.g. ["#1e3c72", "#87ceeb"].',
        ),
    ],
    shape: GradientShape = "linear",
    start: Annotated[Point | None, Field(description="[x, y] where the first color is.")] = None,
    end: Annotated[Point | None, Field(description="[x, y] where the last color is.")] = None,
    layer_id: Annotated[
        int | None, Field(description="Paint on this layer instead of a new one.")
    ] = None,
    name: Annotated[
        str | None,
        Field(
            min_length=1,
            max_length=MAX_NAME_LENGTH,
            description='Name for the new layer, e.g. "sky".',
        ),
    ] = None,
    image_id: Annotated[
        int | None, Field(description="Image for the new layer. Leave out for the newest.")
    ] = None,
) -> list[Image | str] | JsonDict:
    """Paint a color gradient on a new layer at the top (or on layer_id).

    The colors run from `start` to `end` (image pixels, top-left origin); leave
    both out for top edge to bottom edge, the usual background. Only the
    selection is painted if there is one. See-through colors ("#ffffff00") work.
    shape: "linear" (straight), "radial" (round: start = center, end = edge),
    "bilinear" (mirrored), "square", "conical-*", "shapeburst-*" (follow the
    selection's outline), "spiral-*".

    Examples:
        sky background: draw_gradient(colors=["#1e3c72", "#87ceeb"], name="sky")
        glow: draw_gradient(colors=["#ffffffff", "#ffffff00"], shape="radial",
        start=[256, 256], end=[256, 100])

    Replies with a small picture and JSON with the layer_id.
    """
    args = given_args(
        colors=colors,
        shape=shape,
        start=start,
        end=end,
        layer_id=layer_id,
        name=name,
        image_id=image_id,
    )
    return await run_and_show(ctx, "draw_gradient", args)


# add_text's x/y may be the word "center". Small models fill in every field they see
# (the lite trial: "leave x out to center" was ignored, and a computed middle put the
# text's corner there), so the right choice is a value they can fill in.
CENTER = "center"
Center = Literal["center"]


def pixels_or_none(value: int | Center | None) -> int | None:
    """A position in pixels as given, or None (centered) for "center" or left out."""
    return None if value is None or value == CENTER else value


@server.tool()
async def add_text(
    ctx: Context[AppContext],
    text: Annotated[str, Field(min_length=1, description="The text; \\n starts a new line.")],
    size: Annotated[float, Field(ge=1, le=2000, description="Font size in pixels.")] = 48,
    color: Annotated[HexColor, Field(description='Text color, e.g. "#000000".')] = "#000000",
    font: Annotated[str, Field(min_length=1, description='Font name, e.g. "Serif".')] = (
        "Sans-serif"
    ),
    x: Annotated[
        int | Center | None, Field(description='Left edge in pixels, or "center".')
    ] = CENTER,
    y: Annotated[
        int | Center | None, Field(description='Top edge in pixels, or "center".')
    ] = CENTER,
    align: Annotated[
        Literal["left", "center", "right"], Field(description="Line alignment.")
    ] = "left",
    box_width: Annotated[
        int | None, Field(ge=1, le=MAX_CANVAS_SIZE, description="Wrap text in a box this wide.")
    ] = None,
    box_height: Annotated[
        int | None, Field(ge=1, le=MAX_CANVAS_SIZE, description="Height of that box.")
    ] = None,
    name: LayerName = None,
    image_id: Annotated[
        int | None, Field(description="Image to add it to. Leave out for the newest.")
    ] = None,
) -> list[Image | str] | JsonDict:
    """Add text as a new text layer at the top (still editable in GIMP).

    x, y is the text's top-left corner in pixels. To center the text, use
    "center" instead of a number (the default): the text's size is only known
    once it is set, so a computed middle lands too far right. box_width +
    box_height make a box the text wraps in (text past the bottom is cut off).
    A wrong font lists close names; "Sans-serif", "Serif" and "Monospace"
    always exist.

    Example (a centered title near the top of a 1024 x 512 banner):
        add_text(text="Hello", size=96, color="#ffffff", x="center", y=40)

    Replies with a small picture and JSON (layer_id, the text's real width and height).
    """
    args = given_args(
        text=text,
        size=size,
        color=color,
        font=font,
        x=pixels_or_none(x),  # "center" = not sent: the bridge centers it (it knows the size)
        y=pixels_or_none(y),
        align=align,
        box_width=box_width,
        box_height=box_height,
        name=name,
        image_id=image_id,
    )
    return await run_and_show(ctx, "add_text", args, placed=True)
