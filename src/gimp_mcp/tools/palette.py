"""Tools for brand palettes: save_palette, get_palette, snap_to_palette.

A palette is a GIMP palette (a file in the user's GIMP palettes folder, shown in the
Palettes panel), so it lasts between chats and the user can use it in GIMP too.
"""

from typing import Annotated

from mcp.server.mcpserver import Context, Image
from pydantic import Field

from gimp_mcp.app import (
    MAX_NAME_LENGTH,
    AppContext,
    HexColor,
    JsonDict,
    LayerId,
    call_bridge,
    given_args,
    server,
)
from gimp_mcp.tools.look import run_and_show

DEFAULT_PICK_COUNT = 5  # the bridge has the same default
MAX_PICK_COUNT = 32
MAX_PALETTE_COLORS = 256
PaletteName = Annotated[
    str, Field(min_length=1, max_length=MAX_NAME_LENGTH, description="Palette name.")
]


@server.tool()
async def save_palette(
    ctx: Context[AppContext],
    name: PaletteName,
    colors: Annotated[
        dict[str, HexColor] | None,
        Field(
            min_length=1,
            max_length=MAX_PALETTE_COLORS,
            description='Named hex colors, e.g. {"primary": "#ff6600", "ink": "#222222"}.',
        ),
    ] = None,
    from_image_id: Annotated[
        int | None, Field(description="Pick the main colors of this image's visible layers.")
    ] = None,
    from_layer_id: Annotated[
        int | None, Field(description="Pick the main colors of this layer alone.")
    ] = None,
    count: Annotated[
        int, Field(ge=1, le=MAX_PICK_COUNT, description="How many colors to pick.")
    ] = DEFAULT_PICK_COUNT,
    overwrite: Annotated[
        bool, Field(description="Replace a palette with this name. Only if the user wants that.")
    ] = False,
) -> JsonDict:
    """Save a brand palette in GIMP: given colors, or the main colors picked from an image.

    Give exactly one of colors, from_image_id or from_layer_id. Picking takes the
    most common colors (like GIMP's Palettes > Import from image); each picked
    color has a "share" (% of the picture), so tiny shares are usually edge
    blends you can leave out by saving again with colors. The palette lasts
    between chats (get_palette reads it back) and shows in GIMP's Palettes panel.
    An existing palette is never replaced unless overwrite=true.

    Examples: save_palette(name="Sunny", colors={"primary": "#ff6600",
    "ink": "#222222", "paper": "#ffffff"})
        save_palette(name="From logo", from_image_id=1, count=5)

    Returns {"ok": true, "result": {"name", "colors": [{"name", "hex"} (+ "share"
    when picked)], "replaced"}}.
    """
    args = given_args(
        name=name,
        colors=colors,
        from_image_id=from_image_id,
        from_layer_id=from_layer_id,
        overwrite=overwrite,
    )
    if colors is None:  # count only matters when picking
        args["count"] = count
    return await call_bridge(ctx, "save_palette", args)


@server.tool()
async def get_palette(
    ctx: Context[AppContext],
    name: Annotated[
        str | None,
        Field(
            min_length=1,
            max_length=MAX_NAME_LENGTH,
            description="Palette to read. Leave out: list names.",
        ),
    ] = None,
) -> JsonDict:
    """Read a palette's named colors as hex, to reuse a brand's exact colors.

    Without a name: the names of every palette (yours and GIMP's own).

    Returns {"ok": true, "result": {"name", "editable", "colors": [{"name",
    "hex"}]}}, or {"ok": true, "result": {"palettes": [names]}}.
    """
    return await call_bridge(ctx, "get_palette", given_args(name=name))


@server.tool()
async def snap_to_palette(
    ctx: Context[AppContext],
    layer_id: LayerId,
    palette: Annotated[str, Field(min_length=1, description="Palette name (see get_palette).")],
) -> list[Image | str] | JsonDict:
    """Change one layer's colors to the nearest colors of a palette (exact brand colors).

    Vector shapes and text stay editable: their colors are set to the nearest
    palette color. A pixel layer gets every pixel changed to its nearest palette
    color (GIMP's Indexed conversion, no dithering), soft edges kept, only
    inside the selection if there is one. "Nearest" is GIMP's own choice.

    Example: snap_to_palette(layer_id=7, palette="Sunny")

    Replies with a small picture plus JSON text: {"ok": true, "result":
    {"image_id", "layer_id", "layer_name", "x", "y", "width", "height",
    "palette", "kind" ("vector", "text" or "pixels"), "colors" (the new colors
    of a shape or text), "selection"}}.
    """
    return await run_and_show(ctx, "snap_to_palette", {"layer_id": layer_id, "palette": palette})
