#!/usr/bin/env python3
"""GIMP side of GIMP MCP: a plug-in that runs inside GIMP 3.2.

"Start Bridge" opens a socket on 127.0.0.1 and answers commands from the MCP
server, one newline-delimited JSON message at a time (see docs/ARCHITECTURE.md).

It waits with a blocking select() loop on one thread, like GIMP's own
Script-Fu Server. That only blocks this plug-in's process; GIMP stays usable.
"""

import contextlib
import io
import json
import platform
import select
import socket
import sys
import traceback
from collections.abc import Callable
from typing import Any

import gi

# Pick which versions of GIMP's libraries to load *before* importing them.
gi.require_version("Gimp", "3.0")
gi.require_version("Gegl", "0.4")
from gi.repository import Gegl, Gimp, Gio, GLib, GObject  # noqa: E402  (must follow require_version)

HOST = "127.0.0.1"  # this computer only; never reachable from the network
PORT = 10008
START_PROCEDURE = "python-fu-mcp-start-bridge"

# Reported by "ping" so the server can tell if this plug-in is out of date.
BRIDGE_VERSION = "0.1.0"  # must equal the version in pyproject.toml (a test checks)
PROTOCOL_VERSION = 1  # bump when commands or their arguments change (server checks)

JsonDict = dict[str, Any]


# ---------------------------------------------------------------- command handlers
# Each handler takes the request's "args" and returns the "result" dict.
# To report an expected failure with advice, raise CommandError.


class CommandError(Exception):
    """A command failed in a way we can explain; becomes an error reply with a hint."""

    def __init__(self, error_type: str, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.error_type = error_type
        self.hint = hint


def handle_ping(args: JsonDict) -> JsonDict:
    """Answer a health check, calling GIMP to prove the API works from here."""
    return {
        "pong": True,
        "bridge_version": BRIDGE_VERSION,
        "protocol_version": PROTOCOL_VERSION,
        "gimp_version": Gimp.version(),
        "python_version": platform.python_version(),
        "open_images": len(Gimp.get_images()),
    }


CODE_FILENAME = "<execute_python>"  # shows up in tracebacks, so we can find the model's lines


def handle_execute_python(args: JsonDict) -> JsonDict:
    """Run Python code inside GIMP; return what it printed and its `result` variable."""
    code = args.get("code")
    if not isinstance(code, str) or not code.strip():
        raise CommandError(
            "InvalidArgument",
            "'code' must be a non-empty string of Python code",
            'example args: {"code": "print(Gimp.version())"}',
        )

    # A fresh set of variables per call, with GIMP's libraries already imported.
    namespace: JsonDict = {"Gimp": Gimp, "Gegl": Gegl, "GLib": GLib, "Gio": Gio, "GObject": GObject}
    output = io.StringIO()
    try:
        with contextlib.redirect_stdout(output):  # print() writes into `output`
            exec(compile(code, CODE_FILENAME, "exec"), namespace)
    # Also catch SystemExit: if the code calls exit(), report it; don't stop the bridge.
    except (Exception, SystemExit) as error:
        message = "the code called exit()" if isinstance(error, SystemExit) else str(error)
        raise CommandError(
            type(error).__name__, message, describe_code_error(error, code, output.getvalue())
        ) from error
    finally:
        Gimp.displays_flush()  # show any changes in GIMP's windows

    return {"output": output.getvalue(), "result": to_json_value(namespace.get("result"))}


def describe_code_error(error: BaseException, code: str, printed: str) -> str:
    """Say which line of the model's code failed, plus anything printed before it."""
    if isinstance(error, SyntaxError):
        line_number = error.lineno
    else:
        frames = [
            f for f in traceback.extract_tb(error.__traceback__) if f.filename == CODE_FILENAME
        ]
        line_number = frames[-1].lineno if frames else None

    hint = "Fix the code and try again."
    lines = code.splitlines()
    if line_number is not None and 1 <= line_number <= len(lines):
        hint = f"Failed at line {line_number}: {lines[line_number - 1].strip()}\n{hint}"
    if printed:
        hint += f"\nPrinted before the error:\n{printed}"
    return hint


def to_json_value(value: object) -> object:
    """Make `value` sendable as JSON; parts that aren't (e.g. a Gimp.Layer) become text."""
    try:
        return json.loads(json.dumps(value, default=repr))  # `default` is called for each odd part
    except ValueError:  # e.g. a list that contains itself
        return repr(value)


HANDLERS: dict[str, Callable[[JsonDict], JsonDict]] = {
    "ping": handle_ping,
    "execute_python": handle_execute_python,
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
        except CommandError as error:  # an expected failure, with advice for the model
            return error_response(request_id, error.error_type, str(error), error.hint)
        except Exception as error:  # report every other failure; never crash the bridge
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
