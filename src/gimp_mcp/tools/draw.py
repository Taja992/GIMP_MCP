"""Tools that paint on a layer: draw_shape (later also fill, gradients and paths)."""

from typing import Annotated, Literal

from mcp.server.mcpserver import Context, Image
from pydantic import Field

from gimp_mcp.app import HEX_COLOR_PATTERN, AppContext, JsonDict, call_bridge, server
from gimp_mcp.geometry import smooth_controls
from gimp_mcp.tools.image import MAX_CANVAS_SIZE
from gimp_mcp.tools.look import reply_with_picture

MAX_STROKE_WIDTH = 500  # px (the bridge checks the same limit)
HexColor = Annotated[str, Field(pattern=HEX_COLOR_PATTERN)]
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
        Field(min_length=1, max_length=100, description='Name for the new layer, e.g. "left eye".'),
    ] = None,
    layer_id: Annotated[
        int | None, Field(description="Draw on this layer instead of a new one.")
    ] = None,
    image_id: Annotated[
        int | None, Field(description="Image for the new layer. Leave out for the newest.")
    ] = None,
) -> list[Image | str] | JsonDict:
    """Draw a rectangle, ellipse, line, polygon or smooth curve, filled and/or outlined.

    Each call puts the shape on its own new transparent layer at the top (named
    `name`, or the shape), so one shape can be fixed or hidden alone; give
    layer_id to draw on an existing layer instead. Coordinates are pixels from
    the image's top-left. Colors are hex only.

    rectangle/ellipse: x, y is the TOP-LEFT corner of the box, not the center.
    To center a shape of size w x h on an image of size W x H, use
    x = (W - w) / 2 and y = (H - h) / 2. The outline is drawn inside the box.
    line/polygon: points, e.g. [[10, 10], [200, 10], [100, 150]]; a line
    joins them in order with straight segments (needs stroke_color, no fill), a
    polygon also closes. curve/closed_curve: the same, but one smooth curve
    through every point (closed_curve loops back and can be filled). A smile is
    a curve through its left corner, lowest middle point and right corner; give
    more points (e.g. 5) for a rounder curve, since it runs straight near the ends.

    Example (a yellow circle of 200 px with a black outline, centered on 512 x 512):
        draw_shape(shape="ellipse", x=156, y=156, width=200, height=200,
                   fill_color="#ffcc00", stroke_color="#000000", stroke_width=4,
                   name="face")
    Example (a smile on that face):
        draw_shape(shape="curve", points=[[200, 270], [256, 300], [312, 270]],
                   stroke_color="#000000", stroke_width=6, name="mouth")

    Replies with a small picture of the image plus JSON text: {"ok": true,
    "result": {"image_id", "layer_id", "layer_name", "shape", "box" ({"x", "y",
    "width", "height"})}, "preview", "next"}. Errors return {"ok": false, ...}.
    """
    given = {
        "shape": shape,
        "x": x,
        "y": y,
        "width": width,
        "height": height,
        "points": points,
        "fill_color": fill_color,
        "stroke_color": stroke_color,
        "stroke_width": stroke_width,
        "name": name,
        "layer_id": layer_id,
        "image_id": image_id,
    }
    # Only what the model gave: the bridge checks which arguments fit which shape.
    args = {key: value for key, value in given.items() if value is not None}
    if shape in ("curve", "closed_curve") and points is not None:
        # GIMP draws curves from control points; work out the smooth handles here.
        args["controls"] = smooth_controls(points, closed=shape == "closed_curve")
    reply = await call_bridge(ctx, "draw_shape", args)
    if not reply["ok"]:
        return reply
    # Unlike execute_python, we know which image changed: show that one.
    return await reply_with_picture(ctx, reply, image_id=reply["result"]["image_id"])
