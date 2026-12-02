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


def test_bridge_port_always_comes_from_the_setting():
    # ping_bridge.py once hard-coded 10008 and ignored GIMP_MCP_PORT, so "stop the
    # test bridge on 10009" stopped the user's real bridge instead.
    # Rule: the number lives only in bridge_client.py (DEFAULT_PORT) and in the
    # plug-in (the listening side, which has no setting); every other user of
    # DEFAULT_PORT also reads GIMP_MCP_PORT.
    allowed = {BRIDGE_FILE, ROOT / "src" / "gimp_mcp" / "bridge_client.py", Path(__file__)}
    hard_coded = [
        str(path.relative_to(ROOT))
        for path in python_files()
        if path not in allowed
        and any(
            isinstance(node, ast.Constant) and node.value == 10008  # code, not docstrings
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        )
    ]
    ignores_setting = [
        path
        for path in files_calling_without("DEFAULT_PORT", "GIMP_MCP_PORT")
        if not path.endswith("bridge_client.py")
    ]

    assert hard_coded == []
    assert ignores_setting == []


def test_execute_python_runs_code_with_hex_colors_only():
    # The bridge swaps in a checked Gegl.Color.new while the model's code runs.
    source = BRIDGE_FILE.read_text(encoding="utf-8")
    [handler] = [
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.FunctionDef) and node.name == "handle_execute_python"
    ]

    assert "hex_colors_only()" in (ast.get_source_segment(source, handler) or "")
