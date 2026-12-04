#!/usr/bin/env python3
"""GIMP side of GIMP MCP: a plug-in that runs inside GIMP 3.2.

"Start Bridge" opens a socket on 127.0.0.1 and answers commands from the MCP
server, one newline-delimited JSON message at a time (see docs/ARCHITECTURE.md).
"Toggle Bridge Autostart" makes GIMP start the bridge by itself at every launch.

It waits with a blocking select() loop on one thread, like GIMP's own
Script-Fu Server. That only blocks this plug-in's process; GIMP stays usable.
"""

import errno
import json
import select
import socket
import sys
from collections.abc import Callable
from pathlib import Path

import gi
from mcp_bridge.adjust import handle_adjust_colors, handle_apply_filter, handle_describe_filter
from mcp_bridge.checkpoints import clear_checkpoints, handle_checkpoint, handle_restore
from mcp_bridge.common import HOST, PORT, CommandError, JsonDict, check_working_image
from mcp_bridge.core import handle_execute_python, handle_ping
from mcp_bridge.draw import handle_add_text, handle_draw_gradient, handle_draw_shape, handle_fill
from mcp_bridge.image import (
    handle_create_canvas,
    handle_export_image,
    handle_export_variants,
    handle_open_image,
    handle_resize_canvas,
)
from mcp_bridge.layers import (
    handle_add_layer,
    handle_delete_layer,
    handle_duplicate_layer,
    handle_merge_down,
    handle_transform_layer,
    handle_update_layer,
)
from mcp_bridge.look import handle_export_preview, handle_get_image_state
from mcp_bridge.palette import handle_get_palette, handle_save_palette, handle_snap_to_palette
from mcp_bridge.procedures import handle_call_procedure, handle_search_procedures
from mcp_bridge.select import handle_select_by_color, handle_select_region
from mcp_bridge.texture import (
    handle_generate_map_set,
    handle_generate_texture,
    handle_make_seamless,
)

# Pick which versions of GIMP's libraries to load *before* importing them.
gi.require_version("Gimp", "3.0")
gi.require_version("Gegl", "0.4")
gi.require_version("Babl", "0.1")
from gi.repository import Gegl, Gimp, GLib, GObject  # noqa: E402  (after require_version)

START_PROCEDURE = "python-fu-mcp-start-bridge"  # menu: Start Bridge
TOGGLE_PROCEDURE = "python-fu-mcp-toggle-autostart"  # menu: Toggle Bridge Autostart
AUTOSTART_PROCEDURE = "python-fu-mcp-autostart"  # no menu; GIMP runs it at every launch
SETTINGS_FILE_NAME = "gimp_mcp_bridge.json"  # saved in GIMP's user settings folder


HANDLERS: dict[str, Callable[[JsonDict], JsonDict]] = {
    "ping": handle_ping,
    "execute_python": handle_execute_python,
    "export_preview": handle_export_preview,
    "get_image_state": handle_get_image_state,
    "create_canvas": handle_create_canvas,
    "draw_shape": handle_draw_shape,
    "fill": handle_fill,
    "draw_gradient": handle_draw_gradient,
    "add_layer": handle_add_layer,
    "update_layer": handle_update_layer,
    "delete_layer": handle_delete_layer,
    "duplicate_layer": handle_duplicate_layer,
    "merge_down": handle_merge_down,
    "adjust_colors": handle_adjust_colors,
    "describe_filter": handle_describe_filter,
    "apply_filter": handle_apply_filter,
    "open_image": handle_open_image,
    "export_image": handle_export_image,
    "select_region": handle_select_region,
    "select_by_color": handle_select_by_color,
    "transform_layer": handle_transform_layer,
    "resize_canvas": handle_resize_canvas,
    "add_text": handle_add_text,
    "make_seamless": handle_make_seamless,
    "generate_texture": handle_generate_texture,
    "generate_map_set": handle_generate_map_set,
    "export_variants": handle_export_variants,
    "save_palette": handle_save_palette,
    "get_palette": handle_get_palette,
    "snap_to_palette": handle_snap_to_palette,
    "checkpoint": handle_checkpoint,
    "restore": handle_restore,
    "search_procedures": handle_search_procedures,
    "call_procedure": handle_call_procedure,
}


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

    # Every socket call below catches OSError: a client that hangs up (the server gave up
    # waiting, or was killed) must only end its own connection, never the bridge.

    def _accept(self) -> None:
        try:
            client, _address = self.listener.accept()
        except OSError:
            return  # the client hung up before we got to it
        self.buffers[client] = b""

    def _read(self, client: socket.socket) -> None:
        try:
            data = client.recv(65536)
        except OSError:
            data = b""  # treat a reset connection like a normal disconnect
        if not data:
            self._drop(client)
            return

        # TCP delivers a stream of bytes, not messages: a message can arrive in
        # pieces, or several at once. Newlines mark where each message ends.
        buffer = self.buffers[client] + data
        while b"\n" in buffer:
            line, buffer = buffer.split(b"\n", 1)
            if not self._send(client, self._handle_line(line)):
                return
        if len(buffer) > MAX_REQUEST_BYTES:
            # No newline in sight: refuse, and hang up, since the rest of this line
            # would arrive later and look like a new (broken) request.
            self._send(client, error_response(None, "InvalidRequest", TOO_LONG, REQUEST_FORMAT))
            self._drop(client)
            return
        self.buffers[client] = buffer

    def _send(self, client: socket.socket, response: JsonDict) -> bool:
        """Send one reply; False (and the client dropped) if it has hung up."""
        try:
            client.sendall(json.dumps(response).encode() + b"\n")
        except OSError:
            self._drop(client)
            return False
        return True

    def _drop(self, client: socket.socket) -> None:
        """Forget a client and close its connection."""
        self.buffers.pop(client, None)
        client.close()

    def _handle_line(self, line: bytes) -> JsonDict:
        """Turn one request line into one response. Never raises."""
        request_id = None
        try:
            request = read_request(line)
            request_id = request.get("id")
            command, args = request_parts(request)

            if command == "stop":  # controls the bridge itself, not GIMP
                self.running = False
                result: JsonDict = {"stopped": True}
            elif command in HANDLERS:
                check_working_image(args)  # one check for every command, before it runs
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
            return error_response(
                request_id, type(error).__name__, str(error), UNEXPECTED_ERROR_HINT
            )
        return {"id": request_id, "ok": True, "result": result}


REQUEST_FORMAT = 'One JSON object per line: {"id": "a1", "cmd": "ping", "args": {}}.'
MAX_REQUEST_BYTES = 16 * 1024 * 1024  # one request line; real ones are kilobytes
TOO_LONG = f"a request line is longer than {MAX_REQUEST_BYTES} bytes (no newline found)"
UNEXPECTED_ERROR_HINT = (
    "Something unexpected went wrong inside GIMP (maybe a bug in the bridge). "
    "Call get_image_state to see how the image is now before trying again."
)


def read_request(line: bytes) -> JsonDict:
    """One request line as a JSON object, or InvalidRequest."""
    try:
        request = json.loads(line)
    except ValueError as error:  # not JSON, or not UTF-8
        raise CommandError(
            "InvalidRequest", f"the request is not JSON ({error})", REQUEST_FORMAT
        ) from error
    if not isinstance(request, dict):
        raise CommandError("InvalidRequest", "the request must be a JSON object", REQUEST_FORMAT)
    return request


def request_parts(request: JsonDict) -> tuple[str, JsonDict]:
    """The command name and its arguments, or InvalidRequest."""
    command, args = request.get("cmd"), request.get("args", {})
    if not isinstance(command, str) or not command:
        raise CommandError("InvalidRequest", 'the request has no "cmd" text', REQUEST_FORMAT)
    if not isinstance(args, dict):
        raise CommandError("InvalidRequest", '"args" must be a JSON object', REQUEST_FORMAT)
    return command, args


def error_response(request_id: object, error_type: str, message: str, hint: str) -> JsonDict:
    """Build the standard error reply (see docs/ARCHITECTURE.md): every error has a hint."""
    error: JsonDict = {"type": error_type, "message": message, "hint": hint}
    return {"id": request_id, "ok": False, "error": error}


# A small JSON file in GIMP's user settings folder, e.g. %APPDATA%\GIMP\3.2\.
# Missing or unreadable file = defaults (autostart off).


def settings_path() -> Path:
    """Where the settings file lives."""
    return Path(Gimp.directory()) / SETTINGS_FILE_NAME


def load_settings() -> JsonDict:
    """Read the settings, or return {} if there's no usable file yet."""
    try:
        settings = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return settings if isinstance(settings, dict) else {}


def save_settings(settings: JsonDict) -> None:
    """Write the settings file (raises OSError if it can't)."""
    settings_path().write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")


def success(procedure: Gimp.Procedure) -> Gimp.ValueArray:
    """The return value for "it worked"."""
    return procedure.new_return_values(Gimp.PDBStatusType.SUCCESS, GLib.Error())


def failure(procedure: Gimp.Procedure, message: str) -> Gimp.ValueArray:
    """Return `message` as an error.

    GIMP shows it in a dialog itself ("Execution error for ..."); calling Gimp.message
    as well showed the same text twice (seen on screen).
    """
    return procedure.new_return_values(Gimp.PDBStatusType.EXECUTION_ERROR, GLib.Error(message))


# "Port already taken": errno's name on Linux/macOS, Winsock's number on Windows.
ADDRESS_IN_USE = {errno.EADDRINUSE, getattr(errno, "WSAEADDRINUSE", errno.EADDRINUSE)}
STOP_COMMAND = "uv run python experiments/ping_bridge.py stop"  # run in the gimp-mcp folder


def cannot_listen_message(error: OSError) -> str:
    """What to tell the user when the bridge can't open its port."""
    if error.errno in ADDRESS_IN_USE:
        return (
            f"A GIMP MCP bridge is already running on {HOST}:{PORT} (started earlier,"
            " or by autostart). To restart it, run this in the gimp-mcp folder:\n\n"
            f"    {STOP_COMMAND}\n\n"
            "then choose Start Bridge again. (If you changed the port, set"
            f" GIMP_MCP_PORT={PORT} first.)"
        )
    return f"GIMP MCP bridge could not listen on {HOST}:{PORT}.\n{error}"


def run_bridge(procedure: Gimp.Procedure, quiet_if_busy: bool) -> Gimp.ValueArray:
    """Listen on HOST:PORT until a "stop" command arrives (or GIMP quits)."""
    try:
        server = BridgeServer(HOST, PORT)
    except OSError as error:
        if quiet_if_busy:  # autostart: a bridge is probably running already; don't nag
            return success(procedure)
        return failure(procedure, cannot_listen_message(error))

    # A plug-in must start GEGL itself before asking it about operations: without this,
    # Gegl.Operation.list_properties lists no settings at all (found end to end).
    Gegl.init(None)
    # Checkpoints last only while the bridge runs. Clear at start too: when GIMP quits,
    # it ends this process without running the cleanup after serve_forever (verified).
    clear_checkpoints()
    Gimp.message(f"GIMP MCP bridge listening on {HOST}:{PORT}")
    try:
        server.serve_forever()
    finally:
        clear_checkpoints()
    Gimp.message("GIMP MCP bridge stopped")
    return success(procedure)


def start_bridge(
    procedure: Gimp.Procedure, config: Gimp.ProcedureConfig, data: object
) -> Gimp.ValueArray:
    """Menu "Start Bridge": run the bridge now."""
    return run_bridge(procedure, quiet_if_busy=False)


def autostart_bridge(
    procedure: Gimp.Procedure, config: Gimp.ProcedureConfig, data: object
) -> Gimp.ValueArray:
    """Run by GIMP at every launch; starts the bridge only if autostart is turned on."""
    procedure.persistent_ready()  # tell GIMP we're up first, or its startup waits forever
    if not load_settings().get("autostart", False):
        return success(procedure)  # autostart is off: do nothing
    return run_bridge(procedure, quiet_if_busy=True)


def toggle_autostart(
    procedure: Gimp.Procedure, config: Gimp.ProcedureConfig, data: object
) -> Gimp.ValueArray:
    """Menu "Toggle Bridge Autostart": flip the setting and say what it is now."""
    settings = load_settings()
    settings["autostart"] = not settings.get("autostart", False)
    try:
        save_settings(settings)
    except OSError as error:
        return failure(procedure, f"Could not save {settings_path()}: {error}")

    if settings["autostart"]:
        Gimp.message(
            "GIMP MCP bridge autostart is ON: the bridge starts whenever GIMP launches."
            " Use Start Bridge to start it now."
        )
    else:
        Gimp.message("GIMP MCP bridge autostart is OFF. Use Start Bridge when you need it.")
    return success(procedure)


class GimpMcpBridge(Gimp.PlugIn):
    """The plug-in GIMP loads. GIMP calls the do_* methods to learn what it offers."""

    def do_set_i18n(self, name: str) -> tuple[bool, str | None, str | None]:
        """Turn off translations; this plug-in is English-only for now."""
        return False, None, None

    def do_query_procedures(self) -> list[str]:
        """List the names of the commands (procedures) this plug-in provides."""
        return [START_PROCEDURE, TOGGLE_PROCEDURE, AUTOSTART_PROCEDURE]

    def do_create_procedure(self, name: str) -> Gimp.Procedure | None:
        """Describe one command: what runs, its menu entry, and its arguments."""
        if name == START_PROCEDURE:
            return self._menu_procedure(
                name,
                start_bridge,
                "Start _Bridge",
                "Start the GIMP MCP bridge",
                f"Listens on {HOST}:{PORT} for commands from the GIMP MCP server.",
            )
        if name == TOGGLE_PROCEDURE:
            return self._menu_procedure(
                name,
                toggle_autostart,
                "Toggle Bridge _Autostart",
                "Turn GIMP MCP bridge autostart on or off",
                "When on, the bridge starts by itself every time GIMP launches.",
            )
        if name == AUTOSTART_PROCEDURE:
            # PERSISTENT with no arguments = GIMP starts it at every launch (see GIMP_API.md).
            procedure = Gimp.Procedure.new(
                self, name, Gimp.PDBProcType.PERSISTENT, autostart_bridge, None
            )
            procedure.set_documentation(
                "Start the GIMP MCP bridge at launch if autostart is on",
                "Run by GIMP itself; turn it on with Toggle Bridge Autostart.",
                name,
            )
            procedure.set_attribution("GIMP MCP", "GIMP MCP", "2026")
            return procedure
        return None

    def _menu_procedure(
        self, name: str, run: Callable[..., Gimp.ValueArray], label: str, blurb: str, help_text: str
    ) -> Gimp.Procedure:
        """Build a command shown under Filters → Development → MCP."""
        procedure = Gimp.Procedure.new(self, name, Gimp.PDBProcType.PLUGIN, run, None)
        procedure.set_menu_label(label)
        procedure.add_menu_path("<Image>/Filters/Development/MCP")
        # Clickable whether or not an image is open (by default it needs one).
        procedure.set_sensitivity_mask(
            Gimp.ProcedureSensitivityMask.NO_IMAGE
            | Gimp.ProcedureSensitivityMask.NO_DRAWABLES
            | Gimp.ProcedureSensitivityMask.DRAWABLE
            | Gimp.ProcedureSensitivityMask.DRAWABLES
        )
        procedure.set_documentation(blurb, help_text, name)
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
