"""Tools for whole images: create_canvas, open_image, export_image, resize_canvas."""

from typing import Annotated

from mcp.server.mcpserver import Context, Image
from pydantic import Field

from gimp_mcp.app import (
    COLOR_OR_TRANSPARENT_PATTERN,
    MAX_NAME_LENGTH,
    AppContext,
    JsonDict,
    call_bridge,
    error_result,
    given_args,
    server,
)
from gimp_mcp.tools.look import run_and_show

MAX_CANVAS_SIZE = 8192  # px per side; 8K Blender textures fit (the bridge checks the same limit)


@server.tool()
async def create_canvas(
    ctx: Context[AppContext],
    width: Annotated[int, Field(ge=1, le=MAX_CANVAS_SIZE, description="Width in pixels.")],
    height: Annotated[int, Field(ge=1, le=MAX_CANVAS_SIZE, description="Height in pixels.")],
    background: Annotated[
        str,
        Field(
            pattern=COLOR_OR_TRANSPARENT_PATTERN,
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


@server.tool()
async def open_image(
    ctx: Context[AppContext],
    path: Annotated[str, Field(min_length=1, description="Full path of the image file.")],
) -> list[Image | str] | JsonDict:
    """Open an image file (PNG, JPEG, WebP, TIFF, XCF, ...) in a new GIMP window.

    It becomes the newest image. Replies with a small picture plus JSON text:
    {"ok": true, "result": {"image_id", "name", "width", "height",
    "layer_count", "window"}}. Example: open_image(path="C:/Users/me/photo.jpg").
    """
    return await run_and_show(ctx, "open_image", {"path": path})


@server.tool()
async def export_image(
    ctx: Context[AppContext],
    path: Annotated[
        str, Field(min_length=1, description="Full path to write; the extension picks the format.")
    ],
    image_id: Annotated[
        int | None, Field(description="Image to export. Leave out for the newest.")
    ] = None,
    layer_id: Annotated[
        int | None,
        Field(description="Save only this layer (e.g. one texture map), instead of image_id."),
    ] = None,
    overwrite: Annotated[
        bool, Field(description="Replace the file if it exists. Only if the user wants that.")
    ] = False,
) -> JsonDict:
    """Save an image to a file: .png, .jpg/.jpeg, .webp, .tif/.tiff, .bmp, .xcf or .svg.

    Only call this when the user asks for a file; never save files on your own.

    The visible layers are merged in the file (except .xcf, which keeps layers);
    the image in GIMP is unchanged. Transparency is kept in PNG and WebP. An
    existing file is never replaced unless overwrite=true. In .svg, vector
    shapes (draw_shape vector=true) become real paths with their colors, text
    stays text, and other layers are embedded as pictures.

    layer_id saves just that layer, at the canvas size and as it is painted,
    even if it is hidden: for each map of a texture set (generate_map_set) or
    one part of a logo. The reply then also has "layer_id".

    Returns {"ok": true, "result": {"image_id", "path", "bytes", "width", "height"}}.
    Examples: export_image(path="C:/Users/me/Pictures/logo.png")
        export_image(layer_id=7, path="C:/textures/brick_normal.png")
    """
    if image_id is not None and layer_id is not None:
        return error_result(
            "InvalidArgument",
            "give image_id or layer_id, not both",
            "layer_id alone saves that layer; image_id alone saves the whole image.",
        )
    args = given_args(path=path, image_id=image_id, layer_id=layer_id, overwrite=overwrite)
    return await call_bridge(ctx, "export_image", args)


DEFAULT_VARIANT_SIZES = (16, 32, 48, 64, 128, 256, 512)  # the bridge has the same default
MAX_VARIANTS = 20


@server.tool()
async def export_variants(
    ctx: Context[AppContext],
    folder: Annotated[str, Field(min_length=1, description="Existing folder to save into.")],
    name: Annotated[
        str,
        Field(
            min_length=1, max_length=MAX_NAME_LENGTH, description='File name start, e.g. "logo".'
        ),
    ],
    sizes: Annotated[
        tuple[Annotated[int, Field(ge=1, le=MAX_CANVAS_SIZE)], ...],
        Field(
            min_length=1,
            max_length=MAX_VARIANTS,
            description="Longest side of each file, in pixels.",
        ),
    ] = DEFAULT_VARIANT_SIZES,
    transparent: Annotated[
        bool, Field(description="Leave out the bottom layer (the background) in the files.")
    ] = False,
    favicon: Annotated[
        bool, Field(description="Also write favicon.ico with 16, 32 and 48 px icons.")
    ] = False,
    image_id: Annotated[
        int | None, Field(description="Image to export. Leave out for the newest.")
    ] = None,
    layer_id: Annotated[
        int | None, Field(description="Export only this layer, instead of image_id.")
    ] = None,
    overwrite: Annotated[
        bool, Field(description="Replace existing files. Only if the user wants that.")
    ] = False,
) -> JsonDict:
    """Save a logo as PNG files at several sizes (and a favicon), e.g. for a website or app.

    Only call this when the user asks for files; never save files on your own.

    Each file is <folder>/<name>-<size>.png; size is the longest side, the shape is
    kept (a 600x200 logo at 64 is 64x21). Vector shapes stay sharp and their
    outlines scale with the logo. favicon=true adds <folder>/favicon.ico holding
    16, 32 and 48 px squares (a wide logo is centered on transparency there).
    transparent=true leaves out the bottom layer, e.g. a white background, so
    the files are see-through. The image in GIMP is not changed. Existing files
    are never replaced unless overwrite=true; then nothing is written at all.

    Example: export_variants(folder="C:/Users/me/Pictures/brand", name="logo",
    transparent=true, favicon=true)

    Returns {"ok": true, "result": {"image_id", "files": [{"path", "width",
    "height", "bytes"}, ..., {"path" (favicon.ico), "sizes", "bytes"}]}}.
    """
    if image_id is not None and layer_id is not None:
        return error_result(
            "InvalidArgument",
            "give image_id or layer_id, not both",
            "layer_id alone exports that layer; image_id alone exports the whole image.",
        )
    args = given_args(
        folder=folder,
        name=name,
        sizes=sizes,
        transparent=transparent,
        favicon=favicon,
        image_id=image_id,
        layer_id=layer_id,
        overwrite=overwrite,
    )
    return await call_bridge(ctx, "export_variants", args)


@server.tool()
async def resize_canvas(
    ctx: Context[AppContext],
    width: Annotated[int, Field(ge=1, le=MAX_CANVAS_SIZE, description="New width in pixels.")],
    height: Annotated[int, Field(ge=1, le=MAX_CANVAS_SIZE, description="New height in pixels.")],
    offset_x: Annotated[int, Field(description="Move every layer right by this much.")] = 0,
    offset_y: Annotated[int, Field(description="Move every layer down by this much.")] = 0,
    image_id: Annotated[
        int | None, Field(description="Image to resize. Leave out for the newest.")
    ] = None,
) -> list[Image | str] | JsonDict:
    """Change the canvas size without scaling anything (like Image > Canvas Size).

    Layers keep their size; offset_x/offset_y move them (to grow a 512 canvas
    to 612 with an even 50 px border, use offset_x=50, offset_y=50). New area
    no layer covers is transparent; parts pushed off the canvas are kept, just
    hidden. Replies with a small picture plus JSON text:
    {"ok": true, "result": {"image_id", "width", "height"}}.
    """
    args = given_args(
        width=width, height=height, offset_x=offset_x, offset_y=offset_y, image_id=image_id
    )
    return await run_and_show(ctx, "resize_canvas", args)
