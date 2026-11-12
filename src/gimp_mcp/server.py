"""The MCP server: the tools an LLM client (Claude Desktop, LM Studio, ...) can call.

The client launches this as a subprocess and talks MCP over stdin/stdout.
Each tool forwards its work to GIMP through the bridge (see bridge_client.py).
"""

import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver import Context

from gimp_mcp.bridge_client import DEFAULT_PORT, BridgeClient, BridgeError

JsonDict = dict[str, Any]


@dataclass
class AppContext:
    """Things every tool shares, created once when the server starts."""

    bridge: BridgeClient


@asynccontextmanager
async def lifespan(server: MCPServer) -> AsyncGenerator[AppContext, None]:
    """Set up shared things at startup; code after `yield` would run at shutdown.

    The bridge port comes from the GIMP_MCP_PORT environment variable
    (default 10008), in case that port is taken on someone's machine.
    """
    port = int(os.environ.get("GIMP_MCP_PORT", DEFAULT_PORT))
    yield AppContext(bridge=BridgeClient(port=port))


server = MCPServer(
    "GIMP",
    instructions="Drive a live GIMP 3.2 instance. Call ping_gimp first to check the connection.",
    lifespan=lifespan,
)


async def call_bridge(
    ctx: Context[AppContext], command: str, args: JsonDict | None = None
) -> JsonDict:
    """Run a bridge command; turn connection problems into the standard error shape.

    Always returns {"ok": true, "result": ...} or
    {"ok": false, "error": {"type", "message", "hint"}}, never raises,
    so the model can read what went wrong and fix it.
    """
    bridge = ctx.request_context.lifespan_context.bridge
    try:
        reply = await bridge.send(command, args)
    except BridgeError as error:
        return {
            "ok": False,
            "error": {"type": type(error).__name__, "message": error.message, "hint": error.hint},
        }
    reply.pop("id", None)  # the request id is plumbing; the model doesn't need it
    return reply


@server.tool()
async def ping_gimp(ctx: Context[AppContext]) -> JsonDict:
    """Check that GIMP is running and reachable. Call this first.

    Returns {"ok": true, "result": {"pong": true, "gimp_version": "3.2.6",
    "python_version": ..., "open_images": 0}} when connected. If not, returns
    {"ok": false, "error": {...}} whose "hint" says what the user must do.
    """
    return await call_bridge(ctx, "ping")


def main() -> None:
    """Run the server over stdio (what `uv run gimp-mcp` starts)."""
    server.run("stdio")
