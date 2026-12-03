"""The basic tools: ping_gimp (is GIMP there?) and execute_python (run any code in GIMP)."""

import json
from importlib.metadata import version
from typing import Annotated

from mcp.server.mcpserver import Context, Image
from pydantic import Field

from gimp_mcp.app import MAX_ROUNDS, AppContext, JsonDict, call_bridge, error_result, server
from gimp_mcp.bridge_client import DEFAULT_TIMEOUT, PROTOCOL_VERSION
from gimp_mcp.config import ALLOW_PYTHON_SETTING
from gimp_mcp.guidance import auto_preview_text
from gimp_mcp.tools.look import AUTO_PREVIEW_SIZE, PreviewError, render_preview

SERVER_VERSION = version("gimp-mcp")  # from pyproject.toml, via the installed package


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
