"""Tools that choose which part of an image later edits affect: select_region, select_by_color.

A selection limits fills, filters and execute_python edits to the selected area. It
doesn't show in previews, so these tools reply with the selection's box, not a picture.
"""

from typing import Annotated, Literal

from mcp.server.mcpserver import Context
from pydantic import Field

from gimp_mcp.app import HEX_COLOR_PATTERN, AppContext, JsonDict, call_bridge, given_args, server
from gimp_mcp.tools.image import MAX_CANVAS_SIZE

Operation = Annotated[
    Literal["replace", "add", "subtract", "intersect"],
    Field(description="How it combines with the current selection."),
]


@server.tool()
async def select_region(
    ctx: Context[AppContext],
    shape: Literal["rectangle", "ellipse", "all", "none", "invert"],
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
    operation: Operation = "replace",
    image_id: Annotated[
        int | None, Field(description="Image to select in. Leave out for the newest.")
    ] = None,
) -> JsonDict:
    """Select a rectangle or ellipse, everything ("all"), nothing ("none"), or flip it ("invert").

    rectangle/ellipse use a box: x, y is its TOP-LEFT corner, in pixels from the
    image's top-left. operation "add"/"subtract"/"intersect" combines with the
    current selection (rectangle/ellipse only). Returns {"ok": true, "result":
    {"image_id", "selection": {"x", "y", "width", "height"} or null}}.
    Example: select_region(shape="ellipse", x=100, y=100, width=200, height=200).
    """
    args = given_args(
        shape=shape, x=x, y=y, width=width, height=height, operation=operation, image_id=image_id
    )
    return await call_bridge(ctx, "select_region", args)


@server.tool()
async def select_by_color(
    ctx: Context[AppContext],
    color: Annotated[
        str | None,
        Field(pattern=HEX_COLOR_PATTERN, description="Select every pixel of this hex color."),
    ] = None,
    x: Annotated[int | None, Field(description="Or: the area connected to this point.")] = None,
    y: Annotated[int | None, Field(description="Or: the area connected to this point.")] = None,
    threshold: Annotated[
        int, Field(ge=0, le=255, description="How different a color may be and still count.")
    ] = 15,
    operation: Operation = "replace",
    layer_id: Annotated[
        int | None, Field(description="Look at this layer only. Leave out for what's visible.")
    ] = None,
    image_id: Annotated[
        int | None, Field(description="Image to select in. Leave out for the newest.")
    ] = None,
) -> JsonDict:
    """Select by color: every pixel of `color`, or (x, y) the connected area of the color there.

    Give either color or x and y. x, y works like GIMP's magic wand, e.g. x=2,
    y=2 to select a plain background from a corner. threshold 0 = that exact
    color only; higher takes in similar colors (default 15). Looks at the whole
    visible image unless layer_id is given. Returns {"ok": true, "result":
    {"image_id", "selection": {"x", "y", "width", "height"} or null}}.
    """
    args = given_args(
        color=color,
        x=x,
        y=y,
        threshold=threshold,
        operation=operation,
        layer_id=layer_id,
        image_id=image_id,
    )
    return await call_bridge(ctx, "select_by_color", args)
