"""Everything gimp-agent says to GIMP goes through here (through our MCP server).

gimp-agent is just another MCP client: it starts our server as a child process (like
Claude Desktop does). The drawing model gets the server's tools through PydanticAI;
the code's own calls (ping, preview, list images and layers, remove a layer, open a
window, and for the evaluation: open, make and export images) are the functions below. The rest of the agent never touches MCP replies itself, so if a reply's shape
changes, this is the only file to fix (tests/test_gimp_client.py guards that).
"""

import base64
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastmcp.client.client import CallToolResult
from fastmcp.client.transports import StdioTransport
from pydantic_ai import RunContext
from pydantic_ai.mcp import CallToolFunc, MCPToolset, ToolResult

from gimp_agent.settings import server_environment

SHOW_CODE = """\
image = Gimp.Image.get_by_id({image_id})
if not image.is_valid():  # get_by_id gives an object even for a closed image
    result = "closed"
else:
    try:
        Gimp.Display.new(image)
        result = "opened"
    except TypeError:  # GIMP without a screen (headless) can't open windows
        result = "no screen"
"""

REMOVE_CODE = """layer = Gimp.Layer.get_by_id({layer_id})
if layer is None:  # unlike Gimp.Image.get_by_id, an unknown layer id gives None
    result = "missing"
else:
    image = layer.get_image()
    image.undo_group_start()
    image.remove_layer(layer)
    image.undo_group_end()
    Gimp.displays_flush()
    result = "removed"
"""


class LayerListError(Exception):
    """GIMP didn't say which layers exist, so we can't tell the user's layers apart."""


class ToolFailedError(Exception):
    """A tool the code called itself answered {"ok": false}; the message says why."""


# ---------------------------------------------------------------- the server


def gimp_server() -> MCPToolset:
    """Our MCP server, started as a child process when the toolset is opened.

    Use it with `async with gimp_server() as server:`. Its environment comes from
    settings.server_environment(): a copy of this one, with Python in GIMP allowed.
    """
    transport = StdioTransport(
        command=sys.executable, args=["-m", "gimp_mcp.server"], env=server_environment()
    )
    return MCPToolset(transport, process_tool_call=without_checklist)


async def without_checklist(
    ctx: RunContext[Any], call_tool: CallToolFunc, name: str, args: dict[str, Any]
) -> ToolResult:
    """Run the model's tool call, then drop the "next" checklist text from its reply.

    The server adds it for chat apps, where the model must judge its own work. Here a
    separate judge step does that, so the drawing model only draws.
    """
    return drop_next(await call_tool(name, args))


def drop_next(result: ToolResult) -> ToolResult:
    """The same tool result without a "next" field.

    PydanticAI has already turned the server's JSON text into a dict; a reply with a
    picture is a list like [picture, dict].
    """
    if isinstance(result, list):
        return [drop_next(part) for part in result]
    if isinstance(result, dict):
        return {key: value for key, value in result.items() if key != "next"}
    return result


# ---------------------------------------------------------------- the code's own calls


def json_of(result: CallToolResult) -> dict[str, Any]:
    """The JSON text block of a tool reply ({} if there is none)."""
    return next((json.loads(block.text) for block in result.content if block.type == "text"), {})


async def call_json(server: MCPToolset, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    """Call one of our server's tools directly (code, not the model) and read its JSON."""
    return json_of(await server.client.call_tool(tool, args, raise_on_error=False))


async def call_ok(server: MCPToolset, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    """Call one of our server's tools and return its "result"; for calls that must work.

    Raises ToolFailedError with GIMP's message and hint if the tool answered "ok": false.
    """
    reply = await call_json(server, tool, args)
    if not reply.get("ok"):
        error = reply.get("error", {})
        raise ToolFailedError(
            f"{tool} failed: {error.get('message', 'no answer')} {error.get('hint', '')}".strip()
        )
    return reply["result"]


async def open_image(server: MCPToolset, path: Path) -> int:
    """Open an image file in GIMP; returns the new image's id."""
    result = await call_ok(server, "open_image", {"path": str(path)})
    return result["image_id"]


async def create_canvas(server: MCPToolset, width: int, height: int) -> int:
    """Make a new white image; returns its id."""
    result = await call_ok(server, "create_canvas", {"width": width, "height": height})
    return result["image_id"]


async def add_empty_layer(server: MCPToolset, image_id: int, name: str) -> None:
    """Add an empty (transparent) layer called `name` on top of the image."""
    await call_ok(server, "add_layer", {"image_id": image_id, "name": name})


async def export_png(server: MCPToolset, image_id: int, path: Path) -> None:
    """Save the image full size as a PNG (GIMP's own export; never overwrites a file)."""
    await call_ok(server, "export_image", {"path": str(path), "image_id": image_id})


async def ping_problem(server: MCPToolset) -> str | None:
    """None if GIMP answers ping_gimp; otherwise what's wrong and how to fix it."""
    ping = await call_json(server, "ping_gimp", {})
    if ping.get("ok"):
        return None
    error = ping.get("error", {})
    return f"{error.get('message', 'GIMP did not answer.')} {error.get('hint', '')}".strip()


@dataclass(frozen=True)
class Preview:
    """A picture of the newest image, as get_preview sent it."""

    png: bytes
    image_id: int


async def take_preview(server: MCPToolset, image_id: int | None = None) -> Preview | None:
    """A picture of that image (None: the newest) and its id, via get_preview.

    Returns None if there is nothing to show (no image, or GIMP refused).
    """
    args = {} if image_id is None else {"image_id": image_id}
    result = await server.client.call_tool("get_preview", args, raise_on_error=False)
    picture = next(
        (base64.b64decode(block.data) for block in result.content if block.type == "image"), None
    )
    info = json_of(result)
    if picture is None or not info.get("ok"):
        return None
    return Preview(png=picture, image_id=info["result"]["image_id"])


async def open_image_ids(server: MCPToolset) -> set[int]:
    """Ids of the images open right now (empty if none), from get_image_state."""
    state = await call_json(server, "get_image_state", {})
    return {image["image_id"] for image in state.get("result", {}).get("open_images", [])}


async def show_result(server: MCPToolset, image_id: int | None, before: set[int]) -> bool:
    """Open a GIMP window for the final image if this run created it; True if one opened.

    GIMP can't tell us whether an image has a window, but it can't have one if the
    model made it during this run (the draw instructions never open one). Images that
    were open before the run already have their window.
    """
    if image_id is None or image_id in before:
        return False
    reply = await call_json(server, "execute_python", {"code": SHOW_CODE.format(image_id=image_id)})
    return reply.get("result", {}).get("result") == "opened"


async def layer_names(server: MCPToolset) -> dict[int, str]:
    """Every layer in every open image, groups' layers included: id -> name.

    Raises LayerListError if GIMP doesn't answer: the caller protects the layers it
    finds, so "no answer" must never look like "no layers".
    """
    names: dict[int, str] = {}
    newest = await call_json(server, "get_image_state", {})
    if not newest.get("ok"):
        if newest.get("error", {}).get("type") == "NoImage":
            return names  # nothing open: nothing to protect
        raise LayerListError(f"get_image_state failed: {newest.get('error')}")
    for image in newest["result"]["open_images"]:
        names |= await image_layer_names(server, image["image_id"])
    return names


async def image_layer_names(server: MCPToolset, image_id: int) -> dict[int, str]:
    """Every layer of one image, groups' layers included: id -> name.

    Raises LayerListError if GIMP doesn't answer (e.g. the image was closed).
    """
    state = await call_json(server, "get_image_state", {"image_id": image_id})
    if not state.get("ok"):
        raise LayerListError(f"get_image_state failed: {state.get('error')}")
    names: dict[int, str] = {}
    add_layers(state["result"]["layers"], names)
    return names


def add_layers(layers: list[dict[str, Any]], names: dict[int, str]) -> None:
    """Add these layers and their children (groups) to `names`."""
    for layer in layers:
        names[layer["id"]] = layer["name"]
        add_layers(layer.get("children", []), names)


async def remove_layer(server: MCPToolset, layer_id: int) -> bool:
    """Remove one layer (one undo step); False if no layer has that id."""
    reply = await call_json(
        server, "execute_python", {"code": REMOVE_CODE.format(layer_id=layer_id)}
    )
    return reply.get("result", {}).get("result") == "removed"
