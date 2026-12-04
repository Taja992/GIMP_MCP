"""Commands that aren't about one image: ping, and execute_python (run code)."""

import contextlib
import io
import json
import platform
import traceback

import gi

from mcp_bridge.common import (
    BRIDGE_VERSION,
    PROTOCOL_VERSION,
    CommandError,
    JsonDict,
    hex_colors_only,
)

# Pick which versions of GIMP's libraries to load *before* importing them.
gi.require_version("Gimp", "3.0")
gi.require_version("Gegl", "0.4")
gi.require_version("Babl", "0.1")
from gi.repository import Gegl, Gimp, Gio, GLib, GObject  # noqa: E402  (after require_version)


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
        # print() writes into `output`; Gegl.Color.new only takes hex while the code runs.
        with contextlib.redirect_stdout(output), hex_colors_only():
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
