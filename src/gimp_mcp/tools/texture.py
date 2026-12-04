"""Tools for repeating textures (e.g. for Blender materials).

generate_texture, make_seamless and generate_map_set.
"""

from typing import Annotated, Any, Literal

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
from gimp_mcp.guidance import map_set_text, texture_check_text
from gimp_mcp.tools.look import reply_with_picture, run_and_show

# GEGL's generators generate_texture offers (names without "gegl:"; the bridge's GENERATORS
# must match, guard in tests/test_texture.py). describe_filter lists their settings too.
Generator = Literal[
    "noise-solid",
    "perlin-noise",
    "simplex-noise",
    "cell-noise",
    "plasma",
    "sinus",
    "checkerboard",
    "grid",
    "maze",
]


@server.tool()
async def generate_texture(
    ctx: Context[AppContext],
    kind: Generator,
    settings: Annotated[
        dict[str, Any] | None,
        Field(description="GEGL setting names -> values (describe_filter lists them)."),
    ] = None,
    seamless: Annotated[
        bool, Field(description="Repeat without seams (default). false: plain, in the selection.")
    ] = True,
    colors: Annotated[
        list[HexColor] | None,
        Field(
            min_length=2,
            max_length=16,
            description='Recolor dark to light, e.g. ["#3b2a1a", "#c89a5a"]. Leave out: as made.',
        ),
    ] = None,
    layer_id: Annotated[
        int | None, Field(description="Paint over this layer instead of a new one.")
    ] = None,
    name: Annotated[
        str | None,
        Field(
            min_length=1,
            max_length=MAX_NAME_LENGTH,
            description='Name for the new layer, e.g. "stone".',
        ),
    ] = None,
    image_id: Annotated[
        int | None, Field(description="Image for the new layer. Leave out for the newest.")
    ] = None,
) -> list[Image | str] | JsonDict:
    """Fill a layer with a generated texture, e.g. as the base of a Blender material.

    Kinds: noise-solid (soft clouds), perlin-noise, simplex-noise, cell-noise
    (cells, like stone or skin), plasma (colorful clouds), sinus (wavy
    marble-like), checkerboard, grid (lines on transparent), maze. Most come
    out gray; colors recolors by brightness (black -> first color, white ->
    last), the way to get wood, stone or sand tones in one call. settings use
    GEGL's own names (describe_filter lists them; size and tiling are set for
    you); seed changes the random pattern, scale-like settings its size.

    seamless=true (default) makes the texture repeat without seams and changes
    the whole layer (the selection is kept); the layer must cover the canvas.
    checkerboard, grid and maze repeat only if their cell size x, y divides
    the canvas (checkerboard: twice the cell size): see "repeats_evenly".
    seamless=false paints only inside the selection, if any. Without
    layer_id the texture goes on a new layer on top. One undo step.

    Examples:
        generate_texture(kind="cell-noise", colors=["#404040", "#9a9a9a"], name="stone")
        generate_texture(kind="noise-solid", settings={"x-size": 8, "detail": 4, "seed": 7})
        generate_texture(kind="checkerboard", settings={"x": 64, "y": 64})

    Replies with a small picture plus JSON text: {"ok": true, "result":
    {"image_id", "layer_id", "layer_name", "x", "y", "width", "height", "kind",
    "settings", "seamless", "repeats_evenly", "colors", "selection" (null =
    whole layer)}, "next": what to check}.
    """
    args = given_args(
        kind=kind,
        settings=settings,
        seamless=seamless,
        colors=colors,
        layer_id=layer_id,
        name=name,
        image_id=image_id,
    )
    return await run_and_show(ctx, "generate_texture", args, texture=True)


@server.tool()
async def make_seamless(
    ctx: Context[AppContext], layer_id: LayerId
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
    return await run_and_show(ctx, "make_seamless", {"layer_id": layer_id}, texture=True)


@server.tool()
async def generate_map_set(
    ctx: Context[AppContext],
    layer_id: Annotated[
        int, Field(description="The color texture (albedo) layer (ids from get_image_state).")
    ],
    strength: Annotated[
        float | None,
        Field(ge=0.1, le=100, description="How deep the bumps look (default 10)."),
    ] = None,
) -> list[Image | str] | JsonDict:
    """Make the extra maps a Blender material needs from a color texture: height, normal, roughness.

    height: the texture's brightness (bright = raised). normal: bumps for the
    light, from the height, OpenGL style (green up), which is what Blender
    expects; it repeats without seams when the texture does. roughness: the
    brightness inverted, from 25% to 90% (dark cracks rough, bright tops
    smoother); a starting point to adjust with adjust_colors. Each map is a new
    hidden layer above the texture, named "<texture> height" and so on, so the
    image still looks like the texture. The texture layer must cover the
    canvas; make it seamless first if it should repeat. One undo step.

    Then export each map: export_image(layer_id=..., path=".../brick_normal.png").

    Example: generate_map_set(layer_id=2, strength=6)

    Replies with a picture of the normal map plus JSON text: {"ok": true,
    "result": {"image_id", "width", "height", "strength", "maps": {"albedo",
    "height", "normal", "roughness": {"layer_id", "layer_name"}}}, "next"}.
    """
    reply = await call_bridge(
        ctx, "generate_map_set", given_args(layer_id=layer_id, strength=strength)
    )
    if not reply["ok"]:
        return reply
    result = reply["result"]
    layer_ids = {kind: layer["layer_id"] for kind, layer in result["maps"].items()}
    check = map_set_text(layer_ids) + " " + texture_check_text(result["width"], result["height"])
    return await reply_with_picture(
        ctx, reply, image_id=None, layer_id=layer_ids["normal"], extra_next=check
    )
