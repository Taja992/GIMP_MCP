"""The MCP server's entry point: registers every tool and runs the server over stdio.

The client launches this as a subprocess and talks MCP over stdin/stdout. The tools
live in gimp_mcp/tools/<area>.py; the shared parts (the `server` object, call_bridge)
in gimp_mcp/app.py. Each tool forwards its work to GIMP through the bridge.
"""

import anyio

from gimp_mcp.app import PROFILE, server
from gimp_mcp.profiles import tools_to_remove
from gimp_mcp.tools import (
    adjust,
    checkpoints,
    core,
    draw,
    image,
    layers,
    look,
    palette,
    procedures,
    select,
    texture,
)

# Importing a tool file is what registers its tools (@server.tool() runs at import).
# Every file in gimp_mcp/tools must be listed here; tests/test_server.py checks.
TOOL_MODULES = (
    adjust,
    checkpoints,
    core,
    draw,
    image,
    layers,
    look,
    palette,
    procedures,
    select,
    texture,
)


def apply_profile() -> None:
    """Remove the tools the profile (GIMP_MCP_PROFILE) leaves out; full keeps them all."""
    registered = [tool.name for tool in anyio.run(server.list_tools)]
    for name in tools_to_remove(PROFILE, registered):
        server.remove_tool(name)


def main() -> None:
    """Run the server over stdio (what `uv run gimp-mcp` starts).

    The profile is applied here, not at import: tests import `server` and test every
    tool, and tests/test_profiles.py starts this as a child process to test lite.
    """
    apply_profile()
    server.run("stdio")


if __name__ == "__main__":  # also runnable as a file (the Claude Desktop extension's entry_point)
    main()
