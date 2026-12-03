"""Guard tests: GIMP API traps we already fell into must not come back.

Each trap was verified on GIMP 3.2.6 (docs/GIMP_API.md). Ruff can't check
these (they're about which calls go together, or an argument's value), so
these tests scan our Python source instead. Also one rule for the bridge's
replies, checked the same way.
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
    # (Gimp.Layer.get_by_id returns None instead, so it isn't part of this trap.)
    assert files_calling_without("Image.get_by_id(", "is_valid()") == []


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


def test_execute_python_runs_code_with_hex_colors_only():
    # The bridge swaps in a checked Gegl.Color.new while the model's code runs.
    source = BRIDGE_FILE.read_text(encoding="utf-8")
    [handler] = [
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.FunctionDef) and node.name == "handle_execute_python"
    ]

    assert "hex_colors_only()" in (ast.get_source_segment(source, handler) or "")


VERIFY_SCRIPT = ROOT / "experiments" / "verify_gimp_api.py"


def non_ascii_lines(text: str) -> list[int]:
    return [number for number, line in enumerate(text.splitlines(), start=1) if not line.isascii()]


def test_verify_script_is_plain_ascii():
    # gimp-console prints through Windows' cp1252 code page: "→" crashed the script
    # and "°" came out garbled. Write "->" and "deg" instead.
    assert non_ascii_lines(VERIFY_SCRIPT.read_text(encoding="utf-8")) == []


def test_non_ascii_guard_fires():
    assert non_ascii_lines('print("ok")\nprint("a → b")\n') == [2]


def called_name(call: ast.Call) -> str | None:
    """The name a call uses: "f" for f(...) and for module.f(...)."""
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def functions_calling(source: str, name: str) -> set[str]:
    """Names of the top-level functions in `source` that call `name(...)` or `x.name(...)`."""
    return {
        function.name
        for function in ast.parse(source).body
        if isinstance(function, ast.FunctionDef)
        for node in ast.walk(function)
        if isinstance(node, ast.Call) and called_name(node) == name
    }


def test_only_image_state_describes_layers_with_plain_id():
    # describe_layer names the id "id" (fine inside get_image_state's layer list).
    # A command that changed a layer must reply with changed_layer's "layer_id",
    # the name every tool takes as input: add_text once replied with "id".
    callers = functions_calling(BRIDGE_FILE.read_text(encoding="utf-8"), "describe_layer")

    assert callers <= {"handle_get_image_state", "describe_layer"}


def test_describe_layer_guard_fires():
    source = "def handle_add_text(args):\n    return describe_layer(layer)\n"

    assert functions_calling(source, "describe_layer") == {"handle_add_text"}


def four_argument_resizes(source: str) -> list[str]:
    """`x.resize(w, h, ox, oy)` calls whose x isn't `Gimp.Layer` (shown as source)."""
    return [
        ast.unparse(node)
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "resize"
        and len(node.args) == 4
        and ast.unparse(node.func.value) != "Gimp.Layer"
    ]


def test_layer_resize_with_offsets_goes_through_gimp_layer():
    # A text layer's own resize(width, height) hides Layer.resize(w, h, ox, oy):
    # layer.resize(...) with 4 arguments crashed crop on text. Write
    # Gimp.Layer.resize(layer, w, h, ox, oy). (image.resize is Gimp.Image's: fine.)
    offenders = [
        f"{path.relative_to(ROOT)}: {call}"
        for path in python_files()
        for call in four_argument_resizes(path.read_text(encoding="utf-8"))
        if not call.startswith("image.resize(")
    ]

    assert offenders == []


def test_resize_guard_fires():
    source = "layer.resize(10, 10, 0, 0)\nGimp.Layer.resize(layer, 10, 10, 0, 0)\n"

    assert four_argument_resizes(source) == ["layer.resize(10, 10, 0, 0)"]


def test_only_use_paint_color_sets_the_paint_color():
    # GIMP ignores a color's alpha when painting: "#ff000080" came out solid red until
    # use_paint_color turned the alpha into the paint opacity. Paint colors go through it.
    callers = functions_calling(BRIDGE_FILE.read_text(encoding="utf-8"), "context_set_foreground")

    assert callers == {"use_paint_color"}


def test_paint_color_guard_fires():
    source = "def paint(layer):\n    Gimp.context_set_foreground(Gegl.Color.new('#fff'))\n"

    assert functions_calling(source, "context_set_foreground") == {"paint"}
