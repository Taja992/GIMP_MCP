"""Tools that change a layer: transform_layer (later add, update, delete, duplicate, merge)."""

from typing import Annotated, Literal

from mcp.server.mcpserver import Context, Image
from pydantic import Field

from gimp_mcp.app import AppContext, JsonDict, given_args, server
from gimp_mcp.tools.image import MAX_CANVAS_SIZE
from gimp_mcp.tools.look import run_and_show


@server.tool()
async def transform_layer(
    ctx: Context[AppContext],
    layer_id: Annotated[int, Field(description="The layer to change (ids from get_image_state).")],
    operation: Literal["scale", "rotate", "flip", "crop"],
    width: Annotated[
        int | None, Field(ge=1, le=MAX_CANVAS_SIZE, description="New size (scale) or box (crop).")
    ] = None,
    height: Annotated[
        int | None, Field(ge=1, le=MAX_CANVAS_SIZE, description="New size (scale) or box (crop).")
    ] = None,
    x: Annotated[int | None, Field(description="Crop box left edge, in image pixels.")] = None,
    y: Annotated[int | None, Field(description="Crop box top edge, in image pixels.")] = None,
    angle: Annotated[
        float | None, Field(ge=-360, le=360, description="Degrees, positive = clockwise.")
    ] = None,
    direction: Annotated[
        Literal["horizontal", "vertical"] | None, Field(description="Flip direction.")
    ] = None,
) -> list[Image | str] | JsonDict:
    """Scale, rotate, flip or crop one layer.

    scale: width, height = the layer's new size; its top-left corner stays put.
    rotate: angle in degrees, positive = clockwise, around the layer's center;
    the layer grows to fit (nothing is cut off). flip: direction "horizontal"
    (mirror left-right) or "vertical" (upside down). crop: keep only the box
    x, y, width, height (image pixels, top-left corner) of the layer.

    Example: transform_layer(layer_id=7, operation="rotate", angle=15).
    Replies with a small picture plus JSON text: {"ok": true, "result":
    {"image_id", "layer_id", "layer_name", "x", "y", "width", "height"}} (the
    layer now).
    """
    args = given_args(
        layer_id=layer_id,
        operation=operation,
        width=width,
        height=height,
        x=x,
        y=y,
        angle=angle,
        direction=direction,
    )
    return await run_and_show(ctx, "transform_layer", args)
