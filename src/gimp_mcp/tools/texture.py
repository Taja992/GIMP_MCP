"""Tools for repeating textures (e.g. for Blender materials): make_seamless."""

from typing import Annotated

from mcp.server.mcpserver import Context, Image
from pydantic import Field

from gimp_mcp.app import AppContext, JsonDict, server
from gimp_mcp.tools.look import run_and_show


@server.tool()
async def make_seamless(
    ctx: Context[AppContext],
    layer_id: Annotated[int, Field(description="The layer to change (ids from get_image_state).")],
) -> list[Image | str] | JsonDict:
    """Blend a layer's edges so the image repeats without visible seams.

    GIMP's Tile Seamless: the edges are blended with the middle of the image, so
    the right edge flows into the left and the bottom into the top. Works best on
    busy, even textures (noise, stone, grass; contrast drops a little); big shapes
    or a strong left-to-right change get visibly mixed up, and sharp details may
    show faintly twice. The whole layer changes, even if something
    is selected (the selection is kept). The layer must cover the whole canvas,
    because a texture repeats at the canvas edges. One undo step.

    Check the result with get_preview(tiles=2): no lines where the copies meet.

    Example: make_seamless(layer_id=2)

    Replies with a small picture plus JSON text: {"ok": true, "result":
    {"image_id", "layer_id", "layer_name", "x", "y", "width", "height"}}.
    """
    return await run_and_show(ctx, "make_seamless", {"layer_id": layer_id})
