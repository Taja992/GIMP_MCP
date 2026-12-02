"""Send one command to the running GIMP MCP bridge and print the reply.

A quick way to try bridge commands by hand, without the MCP server.
Start the bridge first: GIMP → Filters → Development → MCP → Start Bridge. Then:

    uv run python experiments/ping_bridge.py          # sends "ping"
    uv run python experiments/ping_bridge.py stop     # stops the bridge
    uv run python experiments/ping_bridge.py execute_python '{"code": "print(Gimp.version())"}'

The optional second argument is the command's args as JSON. Like the server,
it uses the port in GIMP_MCP_PORT (default 10008), e.g. a test bridge on 10009.
"""

import json
import os
import socket
import sys
import uuid
from typing import Any

from gimp_mcp.bridge_client import DEFAULT_HOST, DEFAULT_PORT

HOST = DEFAULT_HOST
PORT = int(os.environ.get("GIMP_MCP_PORT", DEFAULT_PORT))  # same setting as the server


def send_command(command: str, args: dict[str, Any]) -> dict[str, Any]:
    """Send one request line and wait for one response line."""
    request = {"id": uuid.uuid4().hex[:8], "cmd": command, "args": args}
    with socket.create_connection((HOST, PORT), timeout=30) as sock:
        sock.sendall(json.dumps(request).encode() + b"\n")
        with sock.makefile("rb") as reader:  # file-like view: lets us read a whole line
            return json.loads(reader.readline())


def main() -> None:
    """Send the command (default "ping") and optional JSON args from the command line."""
    command = sys.argv[1] if len(sys.argv) > 1 else "ping"
    args = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
    try:
        response = send_command(command, args)
    except ConnectionRefusedError:
        sys.exit(f"Nothing is listening on {HOST}:{PORT}. Is the bridge started in GIMP?")
    print(json.dumps(response, indent=2))


if __name__ == "__main__":
    main()
