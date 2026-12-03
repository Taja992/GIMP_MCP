"""Talks to the GIMP bridge plug-in over TCP (wire protocol: docs/ARCHITECTURE.md).

Each call opens a fresh connection, sends one JSON request line, reads one JSON
reply line, and closes. A connection can never go stale (e.g. after GIMP
restarts), and a command is never sent twice by accident.
"""

import asyncio
import contextlib
import json
import os
import uuid
from typing import Any

JsonDict = dict[str, Any]

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 10008
PORT_SETTING = "GIMP_MCP_PORT"
PROTOCOL_VERSION = 5  # the bridge protocol this server speaks; must match the plug-in's
CONNECT_TIMEOUT = 3.0  # seconds; the bridge is on this computer, so it answers fast or not at all
DEFAULT_TIMEOUT = 30.0  # seconds to wait for a reply; filters on big images can be slow
MAX_REPLY_BYTES = 16 * 1024 * 1024  # asyncio's default line limit (64 KiB) is too small


def port_from_env() -> int:
    """Read GIMP_MCP_PORT: the bridge's port, DEFAULT_PORT when unset or empty.

    The only place that reads this setting (a guard test checks). A value that isn't
    a port stops with an error instead of falling back to DEFAULT_PORT: falling back
    could quietly reach the user's real GIMP when a test bridge was meant.

    Raises:
        ValueError: The value isn't a whole number from 1 to 65535.
    """
    value = os.environ.get(PORT_SETTING, "").strip()
    if not value:
        return DEFAULT_PORT
    if value.isascii() and value.isdigit() and 1 <= int(value) <= 65535:
        return int(value)
    raise ValueError(
        f"{PORT_SETTING}={value!r} is not a port number (1 to 65535). "
        f"Fix it, or leave it empty for the default {DEFAULT_PORT}."
    )


class BridgeError(Exception):
    """The bridge couldn't be used. Carries a hint saying what to do about it."""

    def __init__(self, message: str, hint: str) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


class BridgeNotConnectedError(BridgeError):
    """Nothing is listening: GIMP isn't running or the bridge isn't started."""


class BridgeTimeoutError(BridgeError):
    """The bridge took longer than the timeout to reply."""


class BridgeReplyError(BridgeError):
    """The bridge hung up without replying, or sent a reply we can't read."""


class BridgeClient:
    """Sends commands to the GIMP bridge and returns its replies."""

    def __init__(
        self,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        connect_timeout: float = CONNECT_TIMEOUT,
    ) -> None:
        self.host = host
        self.port = port
        self.connect_timeout = connect_timeout

    async def send(
        self, command: str, args: JsonDict | None = None, timeout: float = DEFAULT_TIMEOUT
    ) -> JsonDict:
        """Run one bridge command and return its full reply.

        The reply is returned as-is, whether it says "ok": true or false; a
        failing GIMP command is a normal answer, not a broken connection.

        Args:
            command: The bridge command name, e.g. "ping".
            args: The command's arguments (default: none).
            timeout: Seconds to wait for the reply.

        Returns:
            The reply dict: {"id", "ok", "result"} or {"id", "ok", "error"}.

        Raises:
            BridgeNotConnectedError: Nothing is listening on host:port.
            BridgeTimeoutError: No reply within `timeout` seconds.
            BridgeReplyError: The bridge hung up or sent something unreadable.
        """
        request_id = uuid.uuid4().hex[:8]
        request = {"id": request_id, "cmd": command, "args": args or {}}
        reader, writer = await self._connect()
        try:
            async with asyncio.timeout(timeout):
                writer.write(json.dumps(request).encode() + b"\n")
                await writer.drain()  # wait until the bytes are handed to the OS
                line = await reader.readline()
        except TimeoutError as error:
            raise BridgeTimeoutError(
                f"GIMP did not reply to {command!r} within {timeout:g} s",
                "GIMP may still be working (big image, slow filter) or be stuck on a dialog."
                " Check the GIMP window, then retry with a longer timeout.",
            ) from error
        except (OSError, ValueError) as error:  # ValueError: reply longer than MAX_REPLY_BYTES
            raise BridgeReplyError(
                f"connection to GIMP failed during {command!r}: {error}",
                "Check that GIMP is still running and the bridge is started.",
            ) from error
        finally:
            writer.close()
            with contextlib.suppress(OSError):  # the other side may already be gone
                await writer.wait_closed()
        return _parse_reply(line, request_id, command)

    async def _connect(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        try:
            async with asyncio.timeout(self.connect_timeout):
                return await asyncio.open_connection(self.host, self.port, limit=MAX_REPLY_BYTES)
        except (TimeoutError, OSError) as error:
            raise BridgeNotConnectedError(
                f"GIMP bridge not connected (nothing answering on {self.host}:{self.port})",
                "Start GIMP, then choose Filters > Development > MCP > Start Bridge.",
            ) from error


def _parse_reply(line: bytes, request_id: str, command: str) -> JsonDict:
    """Check that a reply line is a JSON object answering our request."""
    if not line:
        raise BridgeReplyError(
            f"GIMP closed the connection without replying to {command!r}",
            "GIMP may have crashed or the bridge was stopped. Check GIMP and start the bridge.",
        )
    try:
        reply = json.loads(line)
    except json.JSONDecodeError as error:
        raise BridgeReplyError(
            f"GIMP sent a reply that is not valid JSON: {error}",
            "The GIMP plug-in may be outdated or broken. Reinstall it and restart GIMP.",
        ) from error
    if not isinstance(reply, dict) or reply.get("id") != request_id:
        raise BridgeReplyError(
            f"GIMP sent a reply that doesn't match request {request_id!r}",
            "The GIMP plug-in may be outdated or broken. Reinstall it and restart GIMP.",
        )
    return reply
