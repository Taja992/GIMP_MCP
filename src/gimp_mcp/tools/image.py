"""Tools for whole images: create_canvas (later also open, export and resize)."""

from typing import Annotated

from mcp.server.mcpserver import Context
from pydantic import Field

from gimp_mcp.app import AppContext, JsonDict, call_bridge, server

MAX_CANVAS_SIZE = 8192  # px per side; 8K Blender textures fit (the bridge checks the same limit)
# The colors the bridge accepts: "#rgb", "#rrggbb", "#rrggbbaa" or "transparent".
COLOR_OR_TRANSPARENT = r"^(#([0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})|transparent)$"


@server.tool()
async def create_canvas(
    ctx: Context[AppContext],
    width: Annotated[int, Field(ge=1, le=MAX_CANVAS_SIZE, description="Width in pixels.")],
    height: Annotated[int, Field(ge=1, le=MAX_CANVAS_SIZE, description="Height in pixels.")],
    background: Annotated[
        str,
        Field(
            pattern=COLOR_OR_TRANSPARENT,
            description='Fill color as hex ("#ffffff") or "transparent".',
        ),
    ] = "#ffffff",
) -> JsonDict:
    """Make a new image with one layer named "Background", filled with a color.

    Opens it in a GIMP window so the user can watch. It becomes the newest image,
    so tools that take an image_id use it when image_id is left out.

    Sizes are 1 to 8192 pixels. Colors are hex only ("#rgb", "#rrggbb",
    "#rrggbbaa"); names like "white" are refused. "transparent" gives a layer
    with an alpha channel. Example: create_canvas(width=1024, height=1024,
    background="#1e1e1e").

    Returns {"ok": true, "result": {"image_id", "layer_id", "width", "height",
    "window"}}; "window" is "opened", or "no screen" when GIMP runs without one.
    """
    args = {"width": width, "height": height, "background": background}
    return await call_bridge(ctx, "create_canvas", args)
