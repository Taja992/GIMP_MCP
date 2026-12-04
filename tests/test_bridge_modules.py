"""Guards for how the bridge's files fit together (they only run inside GIMP).

The plug-in is gimp_mcp_bridge.py plus its mcp_bridge package. Pyright can't flag a
missing module here (it must ignore missing imports, because `gi` only exists in
GIMP), so these tests check the imports between our own files instead.
"""

import ast

from helpers import BRIDGE_FILE, BRIDGE_FILES, BRIDGE_PACKAGE, bridge_constant

REPO_ROOT = BRIDGE_FILE.parents[2]
MODULES = {path.stem for path in BRIDGE_PACKAGE.glob("*.py")}


def package_imports(source: str) -> list[str]:
    """The module names after `from mcp_bridge.` in the code."""
    return [
        node.module.removeprefix("mcp_bridge.")
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.ImportFrom)
        and node.module is not None
        and node.module.startswith("mcp_bridge.")
    ]


def unknown_modules(source: str) -> list[str]:
    return [name for name in package_imports(source) if name not in MODULES]


def test_bridge_imports_only_modules_that_exist():
    # A typo'd or renamed module would only fail inside GIMP, when the bridge starts.
    offenders = {
        path.name: unknown_modules(path.read_text(encoding="utf-8")) for path in BRIDGE_FILES
    }
    assert {name: bad for name, bad in offenders.items() if bad} == {}


def test_unknown_module_guard_fires():
    source = "from mcp_bridge.common import CommandError\nfrom mcp_bridge.colours import x\n"
    assert unknown_modules(source) == ["colours"]


def imports_the_plug_in_file(source: str) -> bool:
    """True if the code imports gimp_mcp_bridge (the file GIMP runs)."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import) and any(a.name == "gimp_mcp_bridge" for a in node.names):
            return True
        if isinstance(node, ast.ImportFrom) and node.module == "gimp_mcp_bridge":
            return True
    return False


def test_package_never_imports_the_plug_in_file():
    # GIMP runs gimp_mcp_bridge.py as __main__: importing it by name would load a second
    # copy (a second HANDLERS, a second plug-in class). Shared parts belong in common.py.
    offenders = [
        path.name
        for path in BRIDGE_FILES[1:]
        if imports_the_plug_in_file(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []


def test_plug_in_file_guard_fires():
    assert imports_the_plug_in_file("from gimp_mcp_bridge import HANDLERS\n")
    assert imports_the_plug_in_file("import gimp_mcp_bridge\n")
    assert not imports_the_plug_in_file("from mcp_bridge.common import PORT\n")


def picks_gi_versions_first(source: str) -> bool:
    """True if every `from gi.repository import` comes after a gi.require_version call."""
    seen_version = False
    for node in ast.parse(source).body:
        if isinstance(node, ast.Expr) and "require_version" in ast.unparse(node):
            seen_version = True
        is_gi_import = isinstance(node, ast.ImportFrom) and node.module == "gi.repository"
        if is_gi_import and not seen_version:
            return False
    return True


def test_every_bridge_file_picks_gimp_versions_before_importing_gimp():
    # Without require_version first, PyGObject loads whatever version it finds first
    # (GIMP 2.10 is installed too) and warns. Each module must work imported alone.
    offenders = [
        path.name for path in BRIDGE_FILES if not picks_gi_versions_first(path.read_text("utf-8"))
    ]
    assert offenders == []


def test_gi_version_guard_fires():
    assert not picks_gi_versions_first("import gi\nfrom gi.repository import Gimp\n")
    assert picks_gi_versions_first(
        "import gi\ngi.require_version('Gimp', '3.0')\nfrom gi.repository import Gimp\n"
    )


def stop_command_problem(command: str) -> str | None:
    """Why `command` wouldn't stop the bridge, or None if it would."""
    *_, script, last_word = command.split()
    if not (REPO_ROOT / script).is_file():
        return f"{script} does not exist"
    if last_word != "stop":
        return f"it sends {last_word!r}, not 'stop'"
    return None


def test_the_port_taken_message_names_a_real_stop_command():
    # The "already running" dialog tells the user what to run; a renamed script
    # would leave them a command that fails.
    assert stop_command_problem(str(bridge_constant("STOP_COMMAND"))) is None
    assert 'command == "stop"' in BRIDGE_FILE.read_text(encoding="utf-8")


def test_stop_command_guard_fires():
    assert stop_command_problem("uv run python experiments/pong_bridge.py stop") is not None
    assert stop_command_problem("uv run python experiments/ping_bridge.py ping") is not None
