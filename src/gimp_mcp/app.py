"""The parts every tool shares: the `server` object, its lifespan, and call_bridge.

Tools live in gimp_mcp/tools/<area>.py and register themselves on `server` with
@server.tool() when their file is imported; server.py imports them all and runs it.

These parts live here, not in server.py, because server.py is also run as a file
(the Claude Desktop extension starts it that way). Python then names it `__main__`,
and a tool file importing gimp_mcp.server would load it a second time: a second
`server` object that the tools register on, and the running one would have no tools.
tests/test_server.py fails if anything in the package imports gimp_mcp.server.
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from pydantic import Field

from gimp_mcp.activity import ActivityLog, log_tool_calls, log_tool_list
from gimp_mcp.bridge_client import BridgeClient, BridgeError, JsonDict
from gimp_mcp.config import (
    allow_python_from_env,
    log_path_from_env,
    max_rounds_from_env,
    port_from_env,
    preview_size_from_env,
    profile_from_env,
    timeout_from_env,
)
from gimp_mcp.guidance import instructions_text
from gimp_mcp.schema import compact_tool_list

# The colors tools take, as regex patterns for pydantic's Field(pattern=...); the
# bridge checks the same rule again (HEX_COLOR in the plug-in).
HEX_COLOR = r"#([0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})"  # #rgb #rrggbb #rrggbbaa
HEX_COLOR_PATTERN = rf"^{HEX_COLOR}$"
COLOR_OR_TRANSPARENT_PATTERN = rf"^({HEX_COLOR}|transparent)$"
HexColor = Annotated[str, Field(pattern=HEX_COLOR_PATTERN)]  # a tool argument type

# Argument types several tool files share. Descriptions that differ per tool ("Image to
# export...") stay with their tool: they tell the model what that tool does with it.
MAX_NAME_LENGTH = 100  # layer, palette, checkpoint and file names (the bridge: same, guarded)
LayerId = Annotated[int, Field(description="The layer (ids from get_image_state).")]
LayerName = Annotated[
    str | None, Field(min_length=1, max_length=MAX_NAME_LENGTH, description="Layer name.")
]

# Read once at startup: the server instructions are fixed when `server` is created below.
MAX_ROUNDS = max_rounds_from_env()  # GIMP_MCP_MAX_ROUNDS, see config.py
# Which tools the server offers (profiles.py; server.main() removes the others). A bad
# word stops the server here, before any client connects.
PROFILE = profile_from_env()  # GIMP_MCP_PROFILE


@dataclass
class AppContext:
    """Things every tool shares, created once when the server starts."""

    bridge: BridgeClient
    allow_python: bool  # may execute_python run code in GIMP?
    preview_size: int  # get_preview's default longest side, px (GIMP_MCP_PREVIEW_SIZE)
    activity: ActivityLog | None  # where tool calls are recorded; None = log turned off
    # The image of the last successful reply, like GIMP's active image; None until one
    # comes back. call_bridge keeps it and the bridge checks layers against it.
    working_image_id: int | None = None


@asynccontextmanager
async def lifespan(server: MCPServer) -> AsyncGenerator[AppContext, None]:
    """Set up shared things at startup; code after `yield` would run at shutdown.

    Settings come from config.py: the port, timeout, allow-python, preview size and the
    activity log are read here, each time a client connects (tests rely on that); the
    round count and the profile are read once at import into MAX_ROUNDS and PROFILE,
    because the instructions need them.
    """
    # Settings first: a bad value stops the server before it opens the log file.
    port, allow_python = port_from_env(), allow_python_from_env()
    log_path = log_path_from_env()
    activity = ActivityLog(log_path) if log_path else None
    try:
        yield AppContext(
            bridge=BridgeClient(port=port, timeout=timeout_from_env()),
            allow_python=allow_python,
            preview_size=preview_size_from_env(PROFILE),  # lite: smaller by default
            activity=activity,
        )
    finally:  # server shutting down: close the log file
        if activity:
            activity.close()


server = MCPServer(
    "GIMP",
    instructions=instructions_text(MAX_ROUNDS, PROFILE),  # change-look-fix (guidance.py)
    lifespan=lifespan,
    # Every request passes through these first: the activity log (activity.py: tool calls
    # and tool lists) and the shorter tool schemas the model reads (schema.py).
    middleware=[log_tool_calls, log_tool_list, compact_tool_list],
)


def given_args(**values: object) -> JsonDict:
    """The tool arguments the model gave: everything except the ones left as None.

    The bridge then applies its own defaults and checks which arguments fit together.
    """
    return {name: value for name, value in values.items() if value is not None}


def error_result(error_type: str, message: str, hint: str) -> JsonDict:
    """Build the standard error result the model sees."""
    return {"ok": False, "error": {"type": error_type, "message": message, "hint": hint}}


# The working-image guard. Small models guess layer ids; a guess that exists in another
# open image would change that image without a word. So a changing command that names
# layers but no image carries the working image, and the bridge refuses (WrongImage) a
# layer from any other image. The bridge has the same argument name (guarded).
WORKING_IMAGE_ARG = "working_image_id"
# Bridge commands that only read the layers they're given: a layer of any image is fine.
READS_ONLY_COMMANDS = frozenset(
    {"export_preview", "export_image", "export_variants", "save_palette"}
)


def with_working_image(
    command: str, args: JsonDict | None, working_image_id: int | None
) -> JsonDict | None:
    """`args`, plus the working image when the bridge should check the layers against it.

    Only for a changing command that names a layer (layer_id, above_layer_id, ...) but no
    image: an image_id the model gives is explicit and wins.
    """
    if working_image_id is None or not args or command in READS_ONLY_COMMANDS:
        return args
    if "image_id" in args or not any(name.endswith("layer_id") for name in args):
        return args
    return {**args, WORKING_IMAGE_ARG: working_image_id}


def image_in(reply: JsonDict) -> int | None:
    """The image a successful reply is about ("image_id" in its result), or None."""
    result = reply.get("result")
    if reply["ok"] and isinstance(result, dict) and isinstance(result.get("image_id"), int):
        return result["image_id"]
    return None


async def call_bridge(
    ctx: Context[AppContext],
    command: str,
    args: JsonDict | None = None,
    timeout: float | None = None,
) -> JsonDict:
    """Run a bridge command; turn connection problems into the standard error shape.

    Always returns {"ok": true, "result": ...} or
    {"ok": false, "error": {"type", "message", "hint"}}, never raises,
    so the model can read what went wrong and fix it. Also keeps the working image:
    sends it along when needed, and moves it to the image each successful reply names.
    """
    context = ctx.request_context.lifespan_context
    sent = with_working_image(command, args, context.working_image_id)
    try:
        reply = await context.bridge.send(command, sent, timeout)
    except BridgeError as error:
        return error_result(type(error).__name__, error.message, error.hint)
    reply.pop("id", None)  # the request id is plumbing; the model doesn't need it
    if (image_id := image_in(reply)) is not None:
        context.working_image_id = image_id
    return reply
