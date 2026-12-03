"""The MCP server's entry point: registers every tool and runs the server over stdio.

The client launches this as a subprocess and talks MCP over stdin/stdout. The tools
live in gimp_mcp/tools/<area>.py; the shared parts (the `server` object, call_bridge)
in gimp_mcp/app.py. Each tool forwards its work to GIMP through the bridge.
"""

from gimp_mcp.app import server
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


def main() -> None:
    """Run the server over stdio (what `uv run gimp-mcp` starts)."""
    server.run("stdio")


if __name__ == "__main__":  # also runnable as a file (the Claude Desktop extension's entry_point)
    main()
