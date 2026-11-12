"""Send one command to the running GIMP MCP bridge and print the reply.

A stand-in for the MCP server until Phase 1. Runs on the project's normal Python.
Start the bridge first: GIMP → Filters → Development → MCP → Start Bridge. Then:

    uv run python experiments/ping_bridge.py         # sends "ping"
    uv run python experiments/ping_bridge.py stop    # stops the bridge
"""

import json
import socket
import sys
import uuid
from typing import Any

HOST = "127.0.0.1"
PORT = 10008


def send_command(command: str) -> dict[str, Any]:
    """Send one request line and wait for one response line."""
    request = {"id": uuid.uuid4().hex[:8], "cmd": command, "args": {}}
    with socket.create_connection((HOST, PORT), timeout=5) as sock:
        sock.sendall(json.dumps(request).encode() + b"\n")
        with sock.makefile("rb") as reader:  # file-like view: lets us read a whole line
            return json.loads(reader.readline())


def main() -> None:
    """Send the command from the command line (default "ping")."""
    command = sys.argv[1] if len(sys.argv) > 1 else "ping"
    try:
        response = send_command(command)
    except ConnectionRefusedError:
        sys.exit(f"Nothing is listening on {HOST}:{PORT}. Is the bridge started in GIMP?")
    print(json.dumps(response, indent=2))


if __name__ == "__main__":
    main()
