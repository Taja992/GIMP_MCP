"""Guard tests: GIMP API traps we already fell into must not come back.

Each trap was verified on GIMP 3.2.6 (docs/GIMP_API.md). Ruff can't check
these (they're about which calls go together, or an argument's value), so
these tests scan our Python source instead.
"""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).parent.parent
SOURCE_FOLDERS = ["src", "gimp_plugin", "experiments", "tests"]
BRIDGE_FILE = ROOT / "gimp_plugin" / "gimp_mcp_bridge" / "gimp_mcp_bridge.py"

# A Gegl.Color.new call whose string doesn't start with # or say transparent.
COLOR_NAME_CALL = re.compile(r"""Gegl\.Color\.new\(\s*["'](?!#|transparent)""")


def python_files() -> list[Path]:
    return [path for folder in SOURCE_FOLDERS for path in (ROOT / folder).rglob("*.py")]


def files_calling_without(call: str, required: str) -> list[str]:
    """Files that contain `call` but never `required`."""
    return [
        str(path.relative_to(ROOT))
        for path in python_files()
        if call in (text := path.read_text(encoding="utf-8")) and required not in text
    ]


def test_get_by_id_is_followed_by_is_valid():
    # Gimp.Image.get_by_id(id) returns an object even for ids that don't exist.
    assert files_calling_without("get_by_id(", "is_valid()") == []


def test_merge_visible_layers_is_followed_by_resize():
    # The merged layer is only as big as the visible content until resized to the image.
    assert files_calling_without("merge_visible_layers(", "resize_to_image_size()") == []


def test_no_color_names_in_gegl_color_new():
    # Unknown names silently become see-through cyan; docstrings and examples
    # teach the model, so they must show hex too.
    offenders = [
        f"{path.relative_to(ROOT)}:{number}: {line.strip()}"
        for path in python_files()
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if COLOR_NAME_CALL.search(line)
    ]

    assert offenders == []


def code_constants(path: Path) -> list[object]:
    """Every literal value in a file's code. Docstrings are whole strings, so a value
    like "GIMP_MCP_PORT" only matches where code uses exactly that string."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [node.value for node in ast.walk(tree) if isinstance(node, ast.Constant)]


def test_bridge_port_always_comes_from_the_setting():
    # ping_bridge.py once hard-coded 10008 and ignored GIMP_MCP_PORT, so "stop the
    # test bridge on 10009" stopped the user's real bridge instead. Later the server
    # crashed on an empty GIMP_MCP_PORT because two files each parsed it by hand.
    # Rule: only bridge_client.py knows the number and the setting's name; everyone
    # else calls port_from_env(). The plug-in (the listening side) has no setting.
    # Tests are skipped: they set the variable by name to point servers at mocks.
    allowed = {BRIDGE_FILE, ROOT / "src" / "gimp_mcp" / "bridge_client.py"}
    code_files = [p for p in python_files() if p not in allowed and "tests" not in p.parts]
    offenders = [
        str(path.relative_to(ROOT))
        for path in code_files
        if {10008, "GIMP_MCP_PORT"} & set(code_constants(path))
        or "DEFAULT_PORT" in path.read_text(encoding="utf-8")
    ]

    assert offenders == [], "use bridge_client.port_from_env() / PORT_SETTING instead"


def test_execute_python_runs_code_with_hex_colors_only():
    # The bridge swaps in a checked Gegl.Color.new while the model's code runs.
    source = BRIDGE_FILE.read_text(encoding="utf-8")
    [handler] = [
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.FunctionDef) and node.name == "handle_execute_python"
    ]

    assert "hex_colors_only()" in (ast.get_source_segment(source, handler) or "")
