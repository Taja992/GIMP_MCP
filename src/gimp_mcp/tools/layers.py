"""Tools for layers: add, update, delete, duplicate, merge down, transform."""

from typing import Annotated, Literal

from mcp.server.mcpserver import Context, Image
from pydantic import Field

from gimp_mcp.app import AppContext, HexColor, JsonDict, call_bridge, given_args, server
from gimp_mcp.tools.draw import MAX_STROKE_WIDTH
from gimp_mcp.tools.image import MAX_CANVAS_SIZE
from gimp_mcp.tools.look import run_and_show

# The blend modes update_layer offers (GIMP's names; the bridge's LAYER_MODES must match,
# guard in tests/test_layers.py).
LayerMode = Literal[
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
]
LayerName = Annotated[str | None, Field(min_length=1, max_length=100, description="Layer name.")]
LayerId = Annotated[int, Field(description="The layer (ids from get_image_state).")]


@server.tool()
async def add_layer(
    ctx: Context[AppContext],
    name: LayerName = None,
    fill_color: Annotated[
        HexColor | None, Field(description="Start filled with this color. Leave out: empty.")
    ] = None,
    above_layer_id: Annotated[
        int | None, Field(description="Put it right above this layer. Leave out: on top.")
    ] = None,
    image_id: Annotated[
        int | None, Field(description="Image to add it to. Leave out for the newest.")
    ] = None,
) -> list[Image | str] | JsonDict:
    """Add a new canvas-sized layer: empty (transparent) or filled with one color.

    Example (a background under everything): add_layer(name="background",
    fill_color="#ffffff"), then update_layer(layer_id=..., position=<last>).

    Reply: JSON {"ok": true, "result": {"image_id", "layer_id", "layer_name", "x",
    "y", "width", "height", "opacity", "visible", "mode", "position"}}; a small
    picture too when it was filled.
    """
    args = given_args(
        name=name, fill_color=fill_color, above_layer_id=above_layer_id, image_id=image_id
    )
    if fill_color is None:  # an empty layer changes nothing you can see
        return await call_bridge(ctx, "add_layer", args)
    return await run_and_show(ctx, "add_layer", args)


@server.tool()
async def update_layer(
    ctx: Context[AppContext],
    layer_id: LayerId,
    name: LayerName = None,
    opacity: Annotated[
        float | None, Field(ge=0, le=100, description="0 = invisible, 100 = solid.")
    ] = None,
    visible: Annotated[bool | None, Field(description="Show or hide the layer.")] = None,
    mode: Annotated[LayerMode | None, Field(description="Blend mode.")] = None,
    x: Annotated[int | None, Field(description="Move the layer's left edge here.")] = None,
    y: Annotated[int | None, Field(description="Move the layer's top edge here.")] = None,
    position: Annotated[
        int | None, Field(ge=0, description="Stack order: 0 = top of its group or the image.")
    ] = None,
    fill_color: Annotated[
        HexColor | None, Field(description="Vector shapes only: new solid inside color.")
    ] = None,
    stroke_color: Annotated[
        HexColor | None, Field(description="Vector shapes only: new solid outline color.")
    ] = None,
    stroke_width: Annotated[
        int | None,
        Field(ge=1, le=MAX_STROKE_WIDTH, description="Vector shapes only: outline width in px."),
    ] = None,
) -> list[Image | str] | JsonDict:
    """Change one or more things about a layer; give only what should change.

    opacity makes the whole layer see-through (editable later, unlike
    "#rrggbbaa" paint). x, y move the layer (image pixels, top-left corner).
    position reorders it: 0 is the top, get_image_state lists the order.
    fill_color, stroke_color and stroke_width recolor a vector shape
    (draw_shape vector=true; get_image_state marks it "vector": true) without
    redrawing it; giving one turns that part on. Other layers refuse them.

    Example: update_layer(layer_id=7, opacity=50, mode="multiply").
    Example (recolor a logo shape): update_layer(layer_id=9, fill_color="#1e88e5").

    Reply: JSON {"ok": true, "result": {"image_id", "layer_id", "layer_name", "x",
    "y", "width", "height", "opacity", "visible", "mode", "position"}}; a small
    picture too unless only the name changed.
    """
    args = given_args(
        layer_id=layer_id,
        name=name,
        opacity=opacity,
        visible=visible,
        mode=mode,
        x=x,
        y=y,
        position=position,
        fill_color=fill_color,
        stroke_color=stroke_color,
        stroke_width=stroke_width,
    )
    if args.keys() <= {"layer_id", "name"}:  # a rename (or nothing) changes nothing you can see
        return await call_bridge(ctx, "update_layer", args)
    return await run_and_show(ctx, "update_layer", args)


@server.tool()
async def delete_layer(ctx: Context[AppContext], layer_id: LayerId) -> list[Image | str] | JsonDict:
    """Delete a layer (a group with everything in it). The image's only layer is refused.

    Replies with a small picture plus JSON text: {"ok": true, "result":
    {"image_id", "deleted_layer_id", "layer_count"}}.
    """
    return await run_and_show(ctx, "delete_layer", {"layer_id": layer_id})


@server.tool()
async def duplicate_layer(
    ctx: Context[AppContext], layer_id: LayerId, name: LayerName = None
) -> JsonDict:
    """Copy a layer; the copy goes right above the original (named "<name> copy" unless given).

    Reply (no picture: the image looks the same until the copy is changed):
    {"ok": true, "result": {"image_id", "layer_id", "layer_name", "x", "y",
    "width", "height", "opacity", "visible", "mode", "position"}} for the copy.
    """
    return await call_bridge(ctx, "duplicate_layer", given_args(layer_id=layer_id, name=name))


@server.tool()
async def merge_down(ctx: Context[AppContext], layer_id: LayerId) -> list[Image | str] | JsonDict:
    """Merge a layer into the visible layer below it, making one layer.

    The result is a new layer (new layer_id) that keeps the lower layer's name and
    grows to fit both; it is in normal mode at 100% opacity, with the old modes and
    opacities baked into its pixels.

    Replies with a small picture plus JSON text: {"ok": true, "result":
    {"image_id", "layer_id", "layer_name", "x", "y", "width", "height", "opacity",
    "visible", "mode", "position"}} for the merged layer.
    """
    return await run_and_show(ctx, "merge_down", {"layer_id": layer_id})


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
