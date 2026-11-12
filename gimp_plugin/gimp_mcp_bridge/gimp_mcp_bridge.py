#!/usr/bin/env python3
"""GIMP side of GIMP MCP: a plug-in that runs inside GIMP 3.2.

"Start Bridge" opens a socket on 127.0.0.1 and answers commands from the MCP
server, one newline-delimited JSON message at a time (see docs/ARCHITECTURE.md).

It waits with a blocking select() loop on one thread, like GIMP's own
Script-Fu Server. That only blocks this plug-in's process; GIMP stays usable.
"""

import json
import platform
import select
import socket
import sys
from collections.abc import Callable
from typing import Any

import gi

# Pick which version of GIMP's API to load *before* importing it.
gi.require_version("Gimp", "3.0")
from gi.repository import Gimp, GLib, GObject  # noqa: E402  (must follow require_version)

HOST = "127.0.0.1"  # this computer only; never reachable from the network
PORT = 10008
START_PROCEDURE = "python-fu-mcp-start-bridge"

JsonDict = dict[str, Any]


# ---------------------------------------------------------------- command handlers
# Each handler takes the request's "args" and returns the "result" dict.


def handle_ping(args: JsonDict) -> JsonDict:
    """Answer a health check, calling GIMP to prove the API works from here."""
    return {
        "pong": True,
        "gimp_version": Gimp.version(),
        "python_version": platform.python_version(),
        "open_images": len(Gimp.get_images()),
    }


HANDLERS: dict[str, Callable[[JsonDict], JsonDict]] = {
    "ping": handle_ping,
}


# ---------------------------------------------------------------- socket server


class BridgeServer:
    """Accepts connections and answers newline-delimited JSON commands."""

    def __init__(self, host: str, port: int) -> None:
        self.listener = socket.create_server((host, port))  # raises OSError if port is taken
        self.buffers: dict[socket.socket, bytes] = {}  # partial input per connected client
        self.running = True

    def serve_forever(self) -> None:
        """Sleep until a socket has data, handle it, repeat until told to stop."""
        try:
            while self.running:
                watched = [self.listener, *self.buffers]
                readable, _, _ = select.select(watched, [], [])
                for sock in readable:
                    if sock is self.listener:
                        self._accept()
                    else:
                        self._read(sock)
        finally:
            for client in list(self.buffers):
                client.close()
            self.listener.close()

    def _accept(self) -> None:
        client, _address = self.listener.accept()
        self.buffers[client] = b""

    def _read(self, client: socket.socket) -> None:
        try:
            data = client.recv(65536)
        except OSError:
            data = b""  # treat a reset connection like a normal disconnect
        if not data:
            del self.buffers[client]
            client.close()
            return

        # TCP delivers a stream of bytes, not messages: a message can arrive in
        # pieces, or several at once. Newlines mark where each message ends.
        buffer = self.buffers[client] + data
        while b"\n" in buffer:
            line, buffer = buffer.split(b"\n", 1)
            response = self._handle_line(line)
            client.sendall(json.dumps(response).encode() + b"\n")
        self.buffers[client] = buffer

    def _handle_line(self, line: bytes) -> JsonDict:
        """Turn one request line into one response. Never raises."""
        request_id = None
        try:
            request = json.loads(line)
            request_id = request.get("id")
            command = request["cmd"]
            args = request.get("args", {})

            if command == "stop":  # controls the bridge itself, not GIMP
                self.running = False
                result: JsonDict = {"stopped": True}
            elif command in HANDLERS:
                result = HANDLERS[command](args)
            else:
                return error_response(
                    request_id,
                    "UnknownCommand",
                    f"unknown command {command!r}",
                    f"known commands: {', '.join([*HANDLERS, 'stop'])}",
                )
        except Exception as error:  # report every failure; never crash the bridge
            return error_response(request_id, type(error).__name__, str(error))
        return {"id": request_id, "ok": True, "result": result}


def error_response(request_id: object, error_type: str, message: str, hint: str = "") -> JsonDict:
    """Build the standard error reply (see docs/ARCHITECTURE.md)."""
    error: JsonDict = {"type": error_type, "message": message}
    if hint:
        error["hint"] = hint
    return {"id": request_id, "ok": False, "error": error}


# ---------------------------------------------------------------- GIMP plug-in


def start_bridge(
    procedure: Gimp.Procedure, config: Gimp.ProcedureConfig, data: object
) -> Gimp.ValueArray:
    """Run the bridge until a "stop" command arrives (or GIMP quits)."""
    try:
        server = BridgeServer(HOST, PORT)
    except OSError as error:
        message = f"GIMP MCP bridge could not listen on {HOST}:{PORT} (already running?)\n{error}"
        Gimp.message(message)
        return procedure.new_return_values(Gimp.PDBStatusType.EXECUTION_ERROR, GLib.Error(message))

    Gimp.message(f"GIMP MCP bridge listening on {HOST}:{PORT}")
    server.serve_forever()
    Gimp.message("GIMP MCP bridge stopped")
    return procedure.new_return_values(Gimp.PDBStatusType.SUCCESS, GLib.Error())


class GimpMcpBridge(Gimp.PlugIn):
    """The plug-in GIMP loads. GIMP calls the do_* methods to learn what it offers."""

    def do_set_i18n(self, name: str) -> tuple[bool, str | None, str | None]:
        """Turn off translations; this plug-in is English-only for now."""
        return False, None, None

    def do_query_procedures(self) -> list[str]:
        """List the names of the commands (procedures) this plug-in provides."""
        return [START_PROCEDURE]

    def do_create_procedure(self, name: str) -> Gimp.Procedure | None:
        """Describe one command: what runs, its menu entry, and its arguments."""
        if name != START_PROCEDURE:
            return None

        procedure = Gimp.Procedure.new(self, name, Gimp.PDBProcType.PLUGIN, start_bridge, None)
        procedure.set_menu_label("Start _Bridge")
        procedure.add_menu_path("<Image>/Filters/Development/MCP")
        procedure.set_documentation(
            "Start the GIMP MCP bridge",
            f"Listens on {HOST}:{PORT} for commands from the GIMP MCP server.",
            name,
        )
        procedure.set_attribution("GIMP MCP", "GIMP MCP", "2026")
        # Every menu command must take "run-mode" first: it tells the command
        # whether a person clicked it (interactive) or a script called it.
        procedure.add_enum_argument(
            "run-mode",
            "Run mode",
            "The run mode",
            Gimp.RunMode,
            Gimp.RunMode.INTERACTIVE,
            GObject.ParamFlags.READWRITE,
        )
        return procedure


if __name__ == "__main__":
    Gimp.main(GimpMcpBridge.__gtype__, sys.argv)
