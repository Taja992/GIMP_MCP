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
import socket
import sys
import uuid
from typing import Any

from gimp_mcp.bridge_client import DEFAULT_HOST
from gimp_mcp.config import port_from_env


def send_command(command: str, args: dict[str, Any], port: int) -> dict[str, Any]:
    """Send one request line and wait for one response line."""
    request = {"id": uuid.uuid4().hex[:8], "cmd": command, "args": args}
    with socket.create_connection((DEFAULT_HOST, port), timeout=30) as sock:
        sock.sendall(json.dumps(request).encode() + b"\n")
        with sock.makefile("rb") as reader:  # file-like view: lets us read a whole line
            return json.loads(reader.readline())


def main() -> None:
    """Send the command (default "ping") and optional JSON args from the command line."""
    command = sys.argv[1] if len(sys.argv) > 1 else "ping"
    args = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
    try:
        port = port_from_env()  # same setting, same rules as the server
    except ValueError as error:
        sys.exit(str(error))
    try:
        response = send_command(command, args, port)
    except ConnectionRefusedError:
        sys.exit(f"Nothing is listening on {DEFAULT_HOST}:{port}. Is the bridge started in GIMP?")
    print(json.dumps(response, indent=2))


if __name__ == "__main__":
    main()
