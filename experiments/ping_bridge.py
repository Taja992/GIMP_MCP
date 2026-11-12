"""Send one command to the running GIMP MCP bridge and print the reply.

A quick way to try bridge commands by hand, without the MCP server.
Start the bridge first: GIMP → Filters → Development → MCP → Start Bridge. Then:

    uv run python experiments/ping_bridge.py          # sends "ping"
    uv run python experiments/ping_bridge.py stop     # stops the bridge
    uv run python experiments/ping_bridge.py execute_python '{"code": "print(Gimp.version())"}'

The optional second argument is the command's args as JSON.
"""

import json
import socket
import sys
import uuid
from typing import Any

HOST = "127.0.0.1"
PORT = 10008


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
