"""Tools that look at an image without changing it: get_preview and get_image_state.

Also render_preview, the export-read-shrink helper that execute_python (core.py) uses
for its automatic picture, and render_comparison (get_preview's compare option).
"""

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, TypeVar

from mcp.server.mcpserver import Context, Image
from pydantic import Field

from gimp_mcp.app import (
    MAX_NAME_LENGTH,
    MAX_ROUNDS,
    AppContext,
    JsonDict,
    call_bridge,
    error_result,
    given_args,
    server,
)
from gimp_mcp.guidance import auto_preview_text, checklist_text, texture_check_text
from gimp_mcp.imaging import (
    Comparison,
    ImageTooLargeError,
    Panel,
    make_comparison,
    make_preview,
)


def auto_preview_size(preview_size: int) -> int:
    """The automatic picture after a change: two thirds of get_preview's (768 -> 512 px).

    Smaller because one comes with every change and each stays in the chat.
    """
    return preview_size * 2 // 3


class PreviewError(Exception):
    """No preview could be made. Carries the standard error result for the model.

    Our own exception, not the SDK's ToolError: that one would change the reply the
    model sees, and execute_python treats a missing preview as a note, not a failure.
    """

    def __init__(self, reply: JsonDict) -> None:
        super().__init__(reply["error"]["message"])
        self.reply = reply  # {"ok": false, "error": {"type", "message", "hint"}}


@dataclass(frozen=True)
class RenderedPreview:
    """A preview ready to send: the PNG and its info (sizes, scale, ...)."""

    png: bytes
    info: JsonDict


@dataclass(frozen=True)
class ExportedPng:
    """A picture GIMP exported: the bridge's result (image_id, width, height...) and the PNG."""

    info: JsonDict
    png: bytes


async def export_png(ctx: Context[AppContext], args: JsonDict) -> ExportedPng:
    """Have GIMP export a preview PNG, read it, and delete the temporary file.

    Raises:
        PreviewError: GIMP couldn't export it (e.g. no image open) or the file is unreadable.
    """
    reply = await call_bridge(ctx, "export_preview", args)
    if not reply["ok"]:
        raise PreviewError(reply)
    exported = reply["result"]
    path = Path(exported["path"])
    try:
        return ExportedPng(exported, path.read_bytes())
    except OSError as error:
        raise PreviewError(
            error_result(
                "PreviewFailed",
                f"could not read the preview file GIMP saved: {error}",
                "Try again; if it keeps failing, restart the bridge in GIMP.",
            )
        ) from error
    finally:
        path.unlink(missing_ok=True)  # the temp file is ours to clean up


Result = TypeVar("Result")  # like a C# generic <T>; the server still supports Python 3.11


async def in_worker(make: Callable[..., Result], *args: object) -> Result:
    """Run Pillow work in a worker thread; a file that isn't an image raises PreviewError.

    Resizing a big image takes a moment of CPU time; a worker thread keeps the server
    responsive meanwhile (like Task.Run in C#).
    """
    try:
        return await asyncio.to_thread(make, *args)
    except ImageTooLargeError as error:
        raise PreviewError(
            error_result(
                "PreviewFailed",
                str(error),
                "Scale the image down first (call_procedure gimp-image-scale with a smaller "
                "new-width and new-height), then look again.",
            )
        ) from error
    except OSError as error:  # includes Pillow's UnidentifiedImageError (not an image)
        raise PreviewError(
            error_result(
                "PreviewFailed",
                f"the preview file could not be read as an image: {error}",
                "Try again; if it keeps failing, restart the bridge in GIMP.",
            )
        ) from error


async def render_preview(
    ctx: Context[AppContext], args: JsonDict, max_size: int, grid: bool, tiles: int = 1
) -> RenderedPreview:
    """Export a preview through the bridge and shrink it (used by get_preview and execute_python).

    tiles 2 or 3 shows that many copies across and down (see imaging.make_preview).

    Raises:
        PreviewError: GIMP couldn't export it (e.g. no image open) or the file was bad.
    """
    exported = await export_png(ctx, args)
    preview = await in_worker(make_preview, exported.png, max_size, grid, tiles)
    info = exported.info
    result: JsonDict = {
        "image_id": info["image_id"],
        "width": info["width"],
        "height": info["height"],
        "preview_width": preview.width,
        "preview_height": preview.height,
        # Image pixels per preview pixel, measured on one copy when tiled.
        "scale": round(info["width"] * tiles / preview.width, 4),
    }
    if tiles > 1:
        result["tiles"] = tiles
    if "layer_id" in info:
        result["layer_id"] = info["layer_id"]
    if preview.grid_step is not None:
        result["grid_step"] = preview.grid_step
    return RenderedPreview(preview.png, result)


def panel_info(panel: Panel) -> JsonDict:
    """One picture of a comparison, described like a preview: sizes and scale."""
    return {
        "width": panel.width,
        "height": panel.height,
        "preview_width": panel.preview_width,
        "preview_height": panel.preview_height,
        "scale": round(panel.width / panel.preview_width, 4),
    }


def comparison_info(image_id: int, checkpoint: str, comparison: Comparison) -> JsonDict:
    """get_preview's result for compare: the sheet, each picture, and where it changed."""
    result: JsonDict = {
        "image_id": image_id,
        "width": comparison.after.width,  # the image now
        "height": comparison.after.height,
        "preview_width": comparison.width,
        "preview_height": comparison.height,
        "compare": {
            "checkpoint": checkpoint,
            "layout": comparison.layout,
            "checkpoint_picture": panel_info(comparison.before),
            "now_picture": panel_info(comparison.after),
        },
    }
    if comparison.same_size:  # pixels only line up when the sizes match
        box = comparison.changed_box
        result["changed_box"] = (
            None if box is None else dict(zip(("x", "y", "width", "height"), box, strict=True))
        )
    return result


async def render_comparison(
    ctx: Context[AppContext], image_id: int | None, checkpoint: str, max_size: int
) -> RenderedPreview:
    """Export a checkpoint and the image now, and put them in one labelled preview.

    Raises:
        PreviewError: GIMP couldn't export one of them (e.g. unknown checkpoint).
    """
    before = await export_png(ctx, given_args(image_id=image_id, checkpoint=checkpoint))
    # The same image the checkpoint belongs to, even if a newer image opened meanwhile.
    shown_id = before.info["image_id"]
    now = await export_png(ctx, {"image_id": shown_id})
    labels = (f"checkpoint '{checkpoint}'", "now")
    comparison = await in_worker(make_comparison, before.png, now.png, max_size, labels)
    return RenderedPreview(comparison.png, comparison_info(shown_id, checkpoint, comparison))


async def reply_with_picture(
    ctx: Context[AppContext],
    reply: JsonDict,
    image_id: int | None,
    *,
    layer_id: int | None = None,
    extra_next: str = "",
) -> list[Image | str] | JsonDict:
    """Send a successful change back with a small picture of the image, to check it.

    Small models often skip get_preview and say "done" without looking; a picture in
    the reply can't be skipped. image_id=None shows the newest image (execute_python
    can't know which one its code changed); the "next" text says which image it is.
    layer_id shows that layer alone instead (e.g. a hidden normal map); extra_next is
    added to the "next" text (e.g. the texture tools' seam check).
    """
    args = given_args(image_id=image_id, layer_id=layer_id)
    try:
        size = auto_preview_size(ctx.request_context.lifespan_context.preview_size)
        preview = await render_preview(ctx, args, size, grid=False)
    except PreviewError as error:  # nothing to show (e.g. no image open): not an error
        reply["no_preview"] = str(error)
        return reply
    reply["preview"] = preview.info
    newest = image_id is None and layer_id is None  # a layer names its image
    reply["next"] = auto_preview_text(preview.info["image_id"], MAX_ROUNDS, newest=newest)
    if extra_next:
        reply["next"] += " " + extra_next
    return [Image(data=preview.png, format="png"), json.dumps(reply)]


async def run_and_show(
    ctx: Context[AppContext], command: str, args: JsonDict, *, texture: bool = False
) -> list[Image | str] | JsonDict:
    """Run a bridge command that changes an image, then reply with a picture of it.

    The bridge's result must name the changed image ("image_id"). Errors come back
    as they are, without a picture. texture=True (texture tools) adds the seam and
    size check to "next"; the result must then have "width" and "height".
    """
    reply = await call_bridge(ctx, command, args)
    if not reply["ok"]:
        return reply
    result = reply["result"]
    extra = texture_check_text(result["width"], result["height"]) if texture else ""
    return await reply_with_picture(ctx, reply, image_id=result["image_id"], extra_next=extra)


@server.tool()
async def get_preview(
    ctx: Context[AppContext],
    image_id: Annotated[
        int | None, Field(description="Image to show. Leave out for the newest open image.")
    ] = None,
    max_size: Annotated[
        int | None,
        Field(
            ge=64,
            le=2048,
            description="Longest side of the preview, in pixels. Leave out for the usual size.",
        ),
    ] = None,
    grid: Annotated[
        bool, Field(description="Draw lines labeled in real image pixels, to read positions.")
    ] = False,
    layer_id: Annotated[
        int | None,
        Field(description="Show only this layer (ids from get_image_state). Leave out for all."),
    ] = None,
    tiles: Annotated[
        int,
        Field(
            ge=1, le=3, description="2 or 3: copies across and down, to check a texture's seams."
        ),
    ] = 1,
    compare: Annotated[
        str | None,
        Field(
            min_length=1,
            max_length=MAX_NAME_LENGTH,
            description="A checkpoint name: show it next to the image now.",
        ),
    ] = None,
) -> list[Image | str] | JsonDict:
    """See what an image looks like now: returns a picture plus a JSON info text.

    Shows all visible layers combined, like GIMP's window. Transparent areas
    appear as a grey-and-white checkerboard. The image itself is not changed.

    layer_id shows one layer alone, at its real position on a canvas the size
    of its image (image_id is then not needed). It shows what is painted on
    that layer at full strength, even if the layer is hidden or faded; a group
    shows all its layers. The info then also has "layer_id".

    The info text is {"ok": true, "result": {"image_id", "width", "height",
    "preview_width", "preview_height", "scale"}, "next": how to check the
    picture after a change}. width/height are the real
    image size. Coordinates are pixels from the top-left; multiply a position
    in the preview by "scale" to get the real image position (scale 2.0:
    preview point 100,50 is image point 200,100). Ask for a bigger max_size
    to check fine detail.

    grid=True draws magenta lines whose numbers are real image pixels (x along
    the top, y down the left), so positions can be read off directly; the info
    then also has "grid_step", the image pixels between lines. Leave the grid
    off when judging colors or fine detail.

    tiles=2 or 3 shows the image repeated 2x2 or 3x3, as a repeating texture
    looks in a 3D program: a seam shows as a line where copies meet, and an
    eye-catching spot repeats. The whole sheet fits in max_size; "scale" is
    then for one copy and the info also has "tiles". Not together with grid.

    compare="<checkpoint name>" shows that checkpoint and the image now in one
    picture, labelled, side by side or one above the other; the whole picture
    fits in max_size. The info then has "compare" ("checkpoint", "layout",
    "checkpoint_picture" and "now_picture", each with its sizes and own
    "scale") instead of "scale", and "changed_box" ({"x", "y", "width",
    "height"} in image pixels around everything that looks different, null =
    no change; left out if the sizes differ). Use it to judge a change before
    keeping it or calling restore. Not together with grid, tiles or layer_id.

    Errors return {"ok": false, "error": {...}} with a "hint" instead of a picture.
    """
    if grid and tiles > 1:
        return error_result(
            "InvalidArgument",
            "grid and tiles can't be used together: grid numbers mean nothing on copies",
            "Use tiles to check seams, and a separate get_preview with grid to read positions.",
        )
    if compare is not None and (grid or tiles > 1 or layer_id is not None):
        return error_result(
            "InvalidArgument",
            "compare can't be used with grid, tiles or layer_id",
            "Compare the whole image first; then a separate get_preview for the grid, tiles"
            " or one layer.",
        )
    if max_size is None:
        max_size = ctx.request_context.lifespan_context.preview_size  # GIMP_MCP_PREVIEW_SIZE
    try:
        if compare is None:
            args = given_args(image_id=image_id, layer_id=layer_id)
            preview = await render_preview(ctx, args, max_size, grid, tiles)
        else:
            preview = await render_comparison(ctx, image_id, compare, max_size)
    except PreviewError as error:
        return error.reply
    # "next" carries the checklist: every app shows tool replies to the model,
    # unlike the server instructions, which some apps never pass on.
    info = {"ok": True, "result": preview.info, "next": checklist_text(MAX_ROUNDS)}
    return [Image(data=preview.png, format="png"), json.dumps(info)]


@server.tool()
async def get_image_state(
    ctx: Context[AppContext],
    image_id: Annotated[
        int | None, Field(description="Image to describe. Leave out for the newest open image.")
    ] = None,
) -> JsonDict:
    """Describe an image as JSON: size, layers, selection and colors. Changes nothing.

    Use it to learn layer ids and names before editing, and with get_preview to
    check what you see. Returns {"ok": true, "result": {"image_id", "name",
    "file" (null if never saved), "width", "height", "mode", "unsaved_changes",
    "selection" ({"x", "y", "width", "height"} or null), "foreground" and
    "background" (current colors as hex), "selected_layer_ids", "layers",
    "checkpoints" (this image's, oldest first: name, time, bytes; see
    checkpoint and restore), "open_images" (id, name, size of every open
    image)}}.

    "layers" is top layer first, like GIMP's Layers panel. Each layer has "id",
    "name", "visible", "opacity" (0-100), "mode" (blend mode), "x", "y" (its
    top-left corner in the image), "width", "height", "has_alpha"; a layer group
    also has "children", its own layers in the same form; an editable vector
    shape (draw_shape vector=true) also has "vector": true. Positions are pixels
    from the image's top-left; a layer can stick out past the canvas.
    """
    args = {} if image_id is None else {"image_id": image_id}
    return await call_bridge(ctx, "get_image_state", args)
