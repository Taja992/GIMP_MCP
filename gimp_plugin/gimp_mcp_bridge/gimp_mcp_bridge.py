#!/usr/bin/env python3
"""GIMP side of GIMP MCP: a plug-in that runs inside GIMP 3.2.

For now it only adds a "Say Hello" menu item, to prove GIMP loads the plug-in
and that the GIMP 3 API works. It will grow into the bridge that receives
commands from the MCP server.
"""

import platform
import sys

import gi

# Pick which version of GIMP's API to load *before* importing it.
gi.require_version("Gimp", "3.0")
from gi.repository import Gimp, GLib, GObject  # noqa: E402  (must follow require_version)

HELLO_PROCEDURE = "python-fu-mcp-say-hello"


def say_hello(
    procedure: Gimp.Procedure, config: Gimp.ProcedureConfig, data: object
) -> Gimp.ValueArray:
    """Show a message with GIMP's and Python's versions."""
    Gimp.message(f"Hello from GIMP MCP!\nGIMP {Gimp.version()}\nPython {platform.python_version()}")
    return procedure.new_return_values(Gimp.PDBStatusType.SUCCESS, GLib.Error())


class GimpMcpBridge(Gimp.PlugIn):
    """The plug-in GIMP loads. GIMP calls the do_* methods to learn what it offers."""

    def do_set_i18n(self, name: str) -> tuple[bool, str | None, str | None]:
        """Turn off translations; this plug-in is English-only for now."""
        return False, None, None

    def do_query_procedures(self) -> list[str]:
        """List the names of the commands (procedures) this plug-in provides."""
        return [HELLO_PROCEDURE]

    def do_create_procedure(self, name: str) -> Gimp.Procedure | None:
        """Describe one command: what runs, its menu entry, and its arguments."""
        if name != HELLO_PROCEDURE:
            return None

        procedure = Gimp.Procedure.new(self, name, Gimp.PDBProcType.PLUGIN, say_hello, None)
        procedure.set_menu_label("Say _Hello")
        procedure.add_menu_path("<Image>/Filters/Development/MCP")
        procedure.set_documentation(
            "Say hello from GIMP MCP",
            "Shows GIMP and Python versions to prove the plug-in loaded.",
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
