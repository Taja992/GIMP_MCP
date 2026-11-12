"""A fake GIMP bridge for tests: a real TCP server that speaks the wire protocol.

Tests use real sockets, so the client code under test is exactly what runs
against GIMP. Only the replies are fake.
"""

import asyncio
import json
import socket
from collections.abc import Awaitable, Callable
from importlib.metadata import version
from typing import Any

from gimp_mcp.bridge_client import PROTOCOL_VERSION

JsonDict = dict[str, Any]

# What an up-to-date plug-in answers to "ping".
PING_RESULT: JsonDict = {
    "pong": True,
    "bridge_version": version("gimp-mcp"),
    "protocol_version": PROTOCOL_VERSION,
}


def free_port() -> int:
    """Find a port that nothing is listening on (for "bridge not running" tests)."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# Given a request, return the raw reply line (without the newline),
# or None to hang up without replying.
ReplyFunction = Callable[[JsonDict], Awaitable[bytes | None]]


async def standard_reply(request: JsonDict) -> bytes | None:
    """Answer like the real bridge would, with canned results."""
    if request["cmd"] == "ping":
        reply = {"id": request["id"], "ok": True, "result": PING_RESULT}
    elif request["cmd"] == "execute_python":
        reply = {"id": request["id"], "ok": True, "result": {"output": "hi\n", "result": 42}}
    else:
        error = {"type": "UnknownCommand", "message": f"unknown command {request['cmd']!r}"}
        reply = {"id": request["id"], "ok": False, "error": error}
    return json.dumps(reply).encode()


class MockBridge:
    """Listens on 127.0.0.1 and answers each request line using `reply`."""

    def __init__(self, reply: ReplyFunction = standard_reply) -> None:
        self.reply = reply
        self.requests: list[JsonDict] = []  # every request received, for tests to inspect
        self.port = 0
        self._server: asyncio.Server | None = None

    async def start(self, port: int = 0) -> None:
        """Start listening. Port 0 lets the OS pick a free port."""
        self._server = await asyncio.start_server(self._handle_client, "127.0.0.1", port)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        """Stop listening, like the bridge being stopped or GIMP quitting."""
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            while line := await reader.readline():
                request = json.loads(line)
                self.requests.append(request)
                reply = await self.reply(request)
                if reply is None:
                    break
                writer.write(reply + b"\n")
                await writer.drain()
        except ConnectionError:
            pass  # the client gave up (e.g. it timed out); nothing to do
        finally:
            writer.close()
