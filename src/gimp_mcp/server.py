"""The MCP server: the tools an LLM client (Claude Desktop, LM Studio, ...) can call.

The client launches this as a subprocess and talks MCP over stdin/stdout.
Each tool forwards its work to GIMP through the bridge (see bridge_client.py).
"""

import asyncio
import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Any

from mcp.server import MCPServer
from mcp.server.mcpserver import Context, Image
from pydantic import Field

from gimp_mcp.activity import ActivityLog, log_tool_calls
from gimp_mcp.bridge_client import DEFAULT_TIMEOUT, PROTOCOL_VERSION, BridgeClient, BridgeError
from gimp_mcp.config import (
    ALLOW_PYTHON_SETTING,
    allow_python_from_env,
    log_path_from_env,
    max_rounds_from_env,
    port_from_env,
)
from gimp_mcp.guidance import auto_preview_text, checklist_text, instructions_text
from gimp_mcp.imaging import make_preview

JsonDict = dict[str, Any]

SERVER_VERSION = version("gimp-mcp")  # from pyproject.toml, via the installed package
DEFAULT_PREVIEW_SIZE = 768  # px; local vision models pay tokens by image size (DECISIONS.md)
AUTO_PREVIEW_SIZE = 512  # px; the picture execute_python adds after every run, kept small
# Read once at startup: the server instructions are fixed when `server` is created below.
MAX_ROUNDS = max_rounds_from_env()  # GIMP_MCP_MAX_ROUNDS, see config.py


@dataclass
class AppContext:
    """Things every tool shares, created once when the server starts."""

    bridge: BridgeClient
    allow_python: bool  # may execute_python run code in GIMP?
    activity: ActivityLog | None  # where tool calls are recorded; None = log turned off


@asynccontextmanager
async def lifespan(server: MCPServer) -> AsyncGenerator[AppContext, None]:
    """Set up shared things at startup; code after `yield` would run at shutdown.

    Settings come from config.py: the port, allow-python and the activity log are read
    here, each time a client connects (tests rely on that); the round count is read
    once at import into MAX_ROUNDS, because the instructions need it.
    """
    # Settings first: a bad value stops the server before it opens the log file.
    port, allow_python = port_from_env(), allow_python_from_env()
    log_path = log_path_from_env()
    activity = ActivityLog(log_path) if log_path else None
    try:
        yield AppContext(
            bridge=BridgeClient(port=port),
            allow_python=allow_python,
            activity=activity,
        )
    finally:  # server shutting down: close the log file
        if activity:
            activity.close()


server = MCPServer(
    "GIMP",
    instructions=instructions_text(MAX_ROUNDS),  # the change-look-fix routine (guidance.py)
    lifespan=lifespan,
    middleware=[log_tool_calls],  # every request passes through these first (activity.py)
)


def error_result(error_type: str, message: str, hint: str) -> JsonDict:
    """Build the standard error result the model sees."""
    return {"ok": False, "error": {"type": error_type, "message": message, "hint": hint}}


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


async def call_bridge(
    ctx: Context[AppContext],
    command: str,
    args: JsonDict | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> JsonDict:
    """Run a bridge command; turn connection problems into the standard error shape.

    Always returns {"ok": true, "result": ...} or
    {"ok": false, "error": {"type", "message", "hint"}}, never raises,
    so the model can read what went wrong and fix it.
    """
    bridge = ctx.request_context.lifespan_context.bridge
    try:
        reply = await bridge.send(command, args, timeout)
    except BridgeError as error:
        return error_result(type(error).__name__, error.message, error.hint)
    reply.pop("id", None)  # the request id is plumbing; the model doesn't need it
    return reply


def add_version_notice(reply: JsonDict) -> None:
    """Add a "warning" or "note" to a ping reply if the GIMP plug-in doesn't match.

    Different protocol: the two can't fully work together (warning).
    Same protocol, different version: works, but a newer release exists (note).
    """
    result = reply["result"]
    bridge_protocol = result.get("protocol_version", 0)  # early plug-ins didn't send it
    bridge_version = result.get("bridge_version", "unknown")
    if bridge_protocol != PROTOCOL_VERSION:
        older = "GIMP plug-in" if bridge_protocol < PROTOCOL_VERSION else "MCP server"
        reply["warning"] = (
            f"The {older} is outdated (plug-in protocol {bridge_protocol}, server protocol"
            f" {PROTOCOL_VERSION}); some tools will fail. Tell the user to update the {older},"
            " then restart GIMP and the LLM app."
        )
    elif bridge_version != SERVER_VERSION:
        reply["note"] = (
            f"GIMP plug-in version {bridge_version} differs from server version"
            f" {SERVER_VERSION}. Everything works; the user can update the older one when"
            " convenient."
        )


@server.tool()
async def ping_gimp(ctx: Context[AppContext]) -> JsonDict:
    """Check that GIMP is running and reachable. Call this first.

    Returns {"ok": true, "result": {"pong": true, "bridge_version": ...,
    "gimp_version": "3.2.6", "open_images": 0, ...}} when connected, plus a
    "warning" (tools will fail) or "note" if the GIMP plug-in and server don't
    match; pass those on to the user. If not connected, returns
    {"ok": false, "error": {...}} whose "hint" says what the user must do.
    """
    reply = await call_bridge(ctx, "ping")
    if reply["ok"]:
        add_version_notice(reply)
    return reply


@server.tool()
async def execute_python(
    ctx: Context[AppContext],
    code: Annotated[str, Field(description="Python code to run inside GIMP.")],
    timeout_seconds: Annotated[
        float, Field(ge=1, le=300, description="Seconds to wait for GIMP to finish.")
    ] = DEFAULT_TIMEOUT,
) -> list[Image | str] | JsonDict:
    """Run Python code inside GIMP 3.2 for anything the other tools don't cover.

    Ready to use: Gimp, Gegl, GLib, Gio, GObject (GIMP 3 API). Never use gimpfu
    or pdb.gimp_* (GIMP 2 API; they don't exist here). Coordinates are pixels
    from the top-left. Colors are hex only: Gegl.Color.new("#ffa500") ("#rgb",
    "#rrggbb", "#rrggbbaa" or "transparent"). Color names like "red" are refused.

    Send data back with print() (returned as "output") or by setting a variable
    named `result` to a JSON value (returned as "result"). Variables don't carry
    over between calls. Wrap edits to an existing image in
    image.undo_group_start() / image.undo_group_end() so they undo in one step.
    Errors return {"ok": false, ...} with the failing line in "hint". After a
    timeout GIMP keeps running the code, so wait before sending more.

    After a successful run the reply also has a small picture of the newest
    open image, so you can check your change: the info text then has
    "preview" (image_id, sizes, scale, as in get_preview) and "next" (how to
    check it). With no image open there is no picture, and "no_preview" says
    why. Call get_preview for a bigger view, the grid, or another image.

    Example (draw a red square on a new image and show it):
        image = Gimp.Image.new(256, 256, Gimp.ImageBaseType.RGB)
        layer = Gimp.Layer.new(image, "bg", 256, 256, Gimp.ImageType.RGB_IMAGE,
                               100.0, Gimp.LayerMode.NORMAL)
        image.insert_layer(layer, None, 0)
        layer.fill(Gimp.FillType.WHITE)
        image.select_rectangle(Gimp.ChannelOps.REPLACE, 64, 64, 128, 128)
        Gimp.context_set_foreground(Gegl.Color.new("#ff0000"))
        layer.edit_fill(Gimp.FillType.FOREGROUND)
        Gimp.Selection.none(image)
        Gimp.Display.new(image)
        result = {"image_id": image.get_id()}
    """
    if not ctx.request_context.lifespan_context.allow_python:
        return error_result(
            "PythonDisabled",
            "execute_python is turned off on this server",
            "Use the other tools instead. The user can turn it on by setting"
            f" {ALLOW_PYTHON_SETTING}=1 for the MCP server and restarting it.",
        )
    reply = await call_bridge(ctx, "execute_python", {"code": code}, timeout_seconds)
    if not reply["ok"]:
        return reply

    # Show the result without being asked: small models often skip calling
    # get_preview and say "done" without looking. Python can't know which image
    # the code changed, so this is the newest one; the "next" text says so.
    try:
        preview = await render_preview(ctx, {}, AUTO_PREVIEW_SIZE, grid=False)
    except PreviewError as error:  # nothing to show (e.g. no image open): not an error
        reply["no_preview"] = str(error)
        return reply
    reply["preview"] = preview.info
    reply["next"] = auto_preview_text(preview.info["image_id"], MAX_ROUNDS)
    return [Image(data=preview.png, format="png"), json.dumps(reply)]


async def render_preview(
    ctx: Context[AppContext], args: JsonDict, max_size: int, grid: bool
) -> RenderedPreview:
    """Export a preview through the bridge and shrink it (used by get_preview and execute_python).

    Raises:
        PreviewError: GIMP couldn't export it (e.g. no image open) or the file was bad.
    """
    reply = await call_bridge(ctx, "export_preview", args)
    if not reply["ok"]:
        raise PreviewError(reply)

    exported = reply["result"]
    path = Path(exported["path"])
    try:
        png = path.read_bytes()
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

    try:
        # Resizing a big image takes a moment of CPU time; a worker thread keeps the
        # server responsive meanwhile (like Task.Run in C#).
        preview = await asyncio.to_thread(make_preview, png, max_size, grid)
    except OSError as error:  # includes Pillow's UnidentifiedImageError (not an image)
        raise PreviewError(
            error_result(
                "PreviewFailed",
                f"the preview file could not be read as an image: {error}",
                "Try again; if it keeps failing, restart the bridge in GIMP.",
            )
        ) from error

    result: JsonDict = {
        "image_id": exported["image_id"],
        "width": exported["width"],
        "height": exported["height"],
        "preview_width": preview.width,
        "preview_height": preview.height,
        "scale": round(exported["width"] / preview.width, 4),
    }
    if "layer_id" in exported:
        result["layer_id"] = exported["layer_id"]
    if preview.grid_step is not None:
        result["grid_step"] = preview.grid_step
    return RenderedPreview(preview.png, result)


@server.tool()
async def get_preview(
    ctx: Context[AppContext],
    image_id: Annotated[
        int | None, Field(description="Image to show. Leave out for the newest open image.")
    ] = None,
    max_size: Annotated[
        int, Field(ge=64, le=2048, description="Longest side of the preview, in pixels.")
    ] = DEFAULT_PREVIEW_SIZE,
    grid: Annotated[
        bool, Field(description="Draw lines labeled in real image pixels, to read positions.")
    ] = False,
    layer_id: Annotated[
        int | None,
        Field(description="Show only this layer (ids from get_image_state). Leave out for all."),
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

    Errors return {"ok": false, "error": {...}} with a "hint" instead of a picture.
    """
    args: JsonDict = {}
    if image_id is not None:
        args["image_id"] = image_id
    if layer_id is not None:
        args["layer_id"] = layer_id
    try:
        preview = await render_preview(ctx, args, max_size, grid)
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
    "open_images" (id, name, size of every open image)}}.

    "layers" is top layer first, like GIMP's Layers panel. Each layer has "id",
    "name", "visible", "opacity" (0-100), "mode" (blend mode), "x", "y" (its
    top-left corner in the image), "width", "height", "has_alpha"; a layer group
    also has "children", its own layers in the same form. Positions are pixels
    from the image's top-left; a layer can stick out past the canvas.
    """
    args = {} if image_id is None else {"image_id": image_id}
    return await call_bridge(ctx, "get_image_state", args)


def main() -> None:
    """Run the server over stdio (what `uv run gimp-mcp` starts)."""
    server.run("stdio")


if __name__ == "__main__":  # also runnable as a file (the Claude Desktop extension's entry_point)
    main()
