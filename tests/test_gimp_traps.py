"""Guard tests: GIMP API traps we already fell into must not come back.

Each trap was verified on GIMP 3.2.6 (docs/GIMP_API.md). Ruff can't check
these (they're about which calls go together, or an argument's value), so
these tests scan our Python source instead. Also rules for the bridge's
replies and its socket loop, checked the same way.
"""

import ast
import re
from pathlib import Path

from helpers import bridge_source

ROOT = Path(__file__).parent.parent
SOURCE_FOLDERS = ["src", "gimp_plugin", "experiments", "tests"]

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
    source = bridge_source()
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


SOCKET_CALLS = {"accept", "recv", "send", "sendall"}


def catches_os_error(handler: ast.ExceptHandler) -> bool:
    """True for `except OSError` and `except (..., OSError, ...)`."""
    names = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(isinstance(name, ast.Name) and name.id == "OSError" for name in names)


def unprotected_socket_calls(source: str) -> list[str]:
    """Socket calls in `source` that aren't inside a `try` catching OSError (shown as source)."""
    tree = ast.parse(source)
    protected = {
        id(node)
        for block in ast.walk(tree)
        if isinstance(block, ast.Try) and any(map(catches_os_error, block.handlers))
        for statement in block.body
        for node in ast.walk(statement)
    }
    return [
        ast.unparse(node)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and called_name(node) in SOCKET_CALLS
        if id(node) not in protected
    ]


def test_bridge_socket_calls_survive_a_hang_up():
    # sendall once sat outside the try: a client that hung up before its reply (the server
    # timed out during a long filter) raised ConnectionResetError out of serve_forever and
    # the bridge was gone (shown on the 10009 test GIMP). A hang-up ends one connection only.
    assert unprotected_socket_calls(bridge_source()) == []


def test_socket_call_guard_fires():
    source = (
        "def read(client):\n"
        "    try:\n        data = client.recv(1)\n    except OSError:\n        data = b''\n"
        "    client.sendall(data)\n"
        "    try:\n        client.send(data)\n    except ValueError:\n        pass\n"
    )

    assert unprotected_socket_calls(source) == ["client.sendall(data)", "client.send(data)"]


def test_only_image_state_describes_layers_with_plain_id():
    # describe_layer names the id "id" (fine inside get_image_state's layer list).
    # A command that changed a layer must reply with changed_layer's "layer_id",
    # the name every tool takes as input: add_text once replied with "id".
    callers = functions_calling(bridge_source(), "describe_layer")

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
    callers = functions_calling(bridge_source(), "context_set_foreground")

    assert callers == {"use_paint_color"}


def test_paint_color_guard_fires():
    source = "def paint(layer):\n    Gimp.context_set_foreground(Gegl.Color.new('#fff'))\n"

    assert functions_calling(source, "context_set_foreground") == {"paint"}


def functions_reading(source: str, attribute: str) -> set[str]:
    """Names of the top-level functions in `source` that read `x.attribute`."""
    return {
        function.name
        for function in ast.parse(source).body
        if isinstance(function, ast.FunctionDef)
        for node in ast.walk(function)
        if isinstance(node, ast.Attribute) and node.attr == attribute
    }


def test_only_enum_type_reads_enum_class():
    # Building enums from spec.enum_class for the hundreds of procedure arguments
    # search_procedures describes crashed the plug-in (memory damage: a later enum
    # was named "__gtype__"). enum_type takes GIMP's and GEGL's enums from their
    # type library and keeps spec.enum_class for GEGL filter enums only.
    source = bridge_source()

    assert functions_reading(source, "enum_class") == {"enum_type"}


def test_enum_class_guard_fires():
    source = "def choices(spec):\n    return [v.value_nick for v in spec.enum_class]\n"

    assert functions_reading(source, "enum_class") == {"choices"}


def stroke_widths_without_refresh(source: str) -> set[str]:
    """Top-level functions that set a vector layer's outline width but never call refresh()."""
    return functions_calling(source, "set_stroke_width") - functions_calling(source, "refresh")


def test_vector_outline_width_is_followed_by_refresh():
    # A vector layer doesn't grow for a wider outline until refresh(): a 10 px outline
    # left the layer 96 px wide instead of 100, cutting off the outline's outer half
    # (verify script, check "Vector shapes"). Colors redraw by themselves; the size doesn't.
    offenders = {
        f"{path.relative_to(ROOT)}: {name}"
        for path in python_files()
        for name in stroke_widths_without_refresh(path.read_text(encoding="utf-8"))
    }

    assert offenders == set()


def test_vector_refresh_guard_fires():
    source = (
        "def wide(layer):\n    layer.set_stroke_width(10.0)\n"
        "def wide_ok(layer):\n    layer.set_stroke_width(10.0)\n    layer.refresh()\n"
    )

    assert stroke_widths_without_refresh(source) == {"wide"}


def mentions_xcf(function: ast.FunctionDef) -> bool:
    """True if a text in the function (an f-string part too) contains ".xcf"."""
    return any(
        isinstance(node, ast.Constant) and isinstance(node.value, str) and ".xcf" in node.value
        for node in ast.walk(function)
    )


def xcf_saved_directly(source: str) -> set[str]:
    """Top-level functions that build an .xcf path and save with save_file/file_save themselves."""
    savers = functions_calling(source, "save_file") | functions_calling(source, "file_save")
    return {
        function.name
        for function in ast.parse(source).body
        if isinstance(function, ast.FunctionDef) and mentions_xcf(function)
    } & savers


def test_checkpoints_save_a_copy_of_the_image():
    # Saving the user's image itself as XCF marks it as saved and renames it to the
    # snapshot file (probe before step 51): GIMP would then let the user close real
    # unsaved work without asking. So checkpoint code saves through save_snapshot,
    # which saves a duplicate and deletes it again.
    source = bridge_source()

    assert xcf_saved_directly(source) == set()
    assert "save_snapshot" in functions_calling(source, "duplicate")
    assert "save_snapshot" in functions_calling(source, "delete")


def test_xcf_save_guard_fires():
    source = (
        'def handle_checkpoint(args):\n    save_file(image, folder / f"{n}.xcf")\n'
        'def handle_checkpoint_ok(args):\n    save_snapshot(image, folder / f"{n}.xcf")\n'
    )

    assert xcf_saved_directly(source) == {"handle_checkpoint"}


# Commands that may skip one_undo_step: they change nothing in an image (read, export,
# ping, the model's own Python, palette files, checkpoint snapshots), or they make a new
# image with undo off, like File -> New.
NO_UNDO_STEP_NEEDED = {
    "handle_ping",
    "handle_execute_python",
    "handle_export_preview",
    "handle_get_image_state",
    "handle_describe_filter",
    "handle_export_image",
    "handle_export_variants",
    "handle_create_canvas",
    "handle_open_image",
    "handle_save_palette",
    "handle_get_palette",
    "handle_checkpoint",
    "handle_search_procedures",
}


def handlers_without_undo_step(source: str) -> set[str]:
    """Names of the handle_* functions in `source` that never call one_undo_step."""
    handlers = {
        function.name
        for function in ast.parse(source).body
        if isinstance(function, ast.FunctionDef) and function.name.startswith("handle_")
    }
    return handlers - functions_calling(source, "one_undo_step")


def test_every_changing_command_is_one_undo_step():
    # Undo audit (step 42): one tool call = one Ctrl+Z for the user. A new command that
    # changes an image must wrap its changes in `with one_undo_step(image):`, or be
    # added to NO_UNDO_STEP_NEEDED with a reason.
    missing = handlers_without_undo_step(bridge_source())

    assert missing <= NO_UNDO_STEP_NEEDED


def test_undo_step_guard_fires():
    source = (
        "def handle_blur(args):\n    layer.merge_filter(f)\n"
        "def handle_fill(args):\n    with one_undo_step(image):\n        layer.fill()\n"
    )

    assert handlers_without_undo_step(source) == {"handle_blur"}


def functions_starting_gegl(source: str) -> set[str]:
    """Names of the top-level functions in `source` that call Gegl.init(...)."""
    return {
        function.name
        for function in ast.parse(source).body
        if isinstance(function, ast.FunctionDef)
        for node in ast.walk(function)
        if isinstance(node, ast.Call) and ast.unparse(node.func) == "Gegl.init"
    }


def test_the_bridge_starts_gegl_before_listing_filter_settings():
    # Inside a plug-in, Gegl.Operation.list_properties lists *nothing* until the plug-in
    # calls Gegl.init: describe_filter replied with no settings and apply_filter refused
    # every setting. (The verify script calls Gegl.init itself, so it didn't show.)
    source = bridge_source()

    assert functions_calling(source, "list_properties")  # still the reason for this guard
    assert "run_bridge" in functions_starting_gegl(source)


def test_gegl_start_guard_fires():
    source = "def run_bridge(p):\n    serve()\ndef start():\n    Gegl.init(None)\n"

    assert functions_starting_gegl(source) == {"start"}


TILE, CROP = "gegl:tile", "gegl:crop"  # names kept out of endless_tiles, which scans itself


def endless_tiles(source: str) -> set[str]:
    """Top-level functions that use "gegl:tile" without two "gegl:crop" nodes.

    The tile trick needs one crop to make the repeated layer finite (3 x 3 copies)
    and one to cut out the middle afterwards.
    """

    def strings(function: ast.FunctionDef) -> list[str]:
        return [
            node.value
            for node in ast.walk(function)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        ]

    return {
        function.name
        for function in ast.parse(source).body
        if isinstance(function, ast.FunctionDef)
        and TILE in (found := strings(function))
        and found.count(CROP) < 2
    }


def test_the_tile_trick_never_runs_a_filter_on_an_endless_layer():
    # On an endlessly repeated layer (gegl:tile alone) gaussian-blur, unsharp-mask,
    # cartoon, dropshadow and others silently change nothing. Step 43's check only
    # measured "no seam", which untouched noise passes, so it missed this. The fix:
    # cut the repeat to 3 x 3 copies before the filter (verify script, check "Edges").
    offenders = {
        f"{path.relative_to(ROOT)}: {name}"
        for path in python_files()
        for name in endless_tiles(path.read_text(encoding="utf-8"))
    }

    assert offenders == set()


def test_endless_tile_guard_fires():
    source = (
        "def endless(layer):\n"
        '    graph.create_child("gegl:tile")\n'
        '    graph.create_child("gegl:crop")\n'
        "def finite(layer):\n"
        '    graph.create_child("gegl:tile")\n'
        '    graph.create_child("gegl:crop")\n'
        '    graph.create_child("gegl:crop")\n'
    )

    assert endless_tiles(source) == {"endless"}


# Gimp.Drawable methods marked deprecated in GIMP 3.2 (they warn, and a later GIMP
# removes them), with what to use instead. Each replacement gives the same pixels
# (verified). The verify script also fails on any deprecation warning it meets.
DEPRECATED_GIMP_CALLS = {
    "brightness_contrast": '"gimp:brightness-contrast" filter',
    "hue_saturation": '"gimp:hue-saturation" filter',
    "levels": '"gimp:levels" filter (trc linear)',
    "curves_spline": '"gimp:curves" filter with a Gimp.Curve (trc non-linear)',
    "shadows_highlights": '"gegl:shadows-highlights" filter',
    "color_balance": '"gimp:color-balance" filter',
    "colorize_hsl": '"gimp:colorize" filter, its "color" setting',
    "desaturate": '"gimp:desaturate" filter',
    "invert": '"gegl:invert-gamma" filter',
    "posterize": '"gimp:posterize" filter',
    "threshold": '"gimp:threshold" filter',
}
ALLOWED_SAME_NAME = {"Gimp.Selection"}  # Gimp.Selection.invert is a different, current call
# PyGObject attributes that warn they are deprecated, with what to use instead.
DEPRECATED_ATTRIBUTES = {
    "__enum_values__": "iterate the enum itself: [m.value_nick for m in Gimp.LayerMode]",
}


def deprecated_calls(source: str) -> list[str]:
    """Uses in `source` of DEPRECATED_GIMP_CALLS methods or DEPRECATED_ATTRIBUTES."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in DEPRECATED_GIMP_CALLS
            and ast.unparse(node.func.value) not in ALLOWED_SAME_NAME
        ) or (isinstance(node, ast.Attribute) and node.attr in DEPRECATED_ATTRIBUTES):
            found.append(ast.unparse(node))
    return found


def test_no_deprecated_gimp_calls():
    # GIMP 3.2 deprecated most Drawable color methods (curves_spline, levels,
    # brightness_contrast...): they still worked but warned. adjust_colors now runs
    # GIMP's own color filters through merge_gimp_filter instead. PyGObject also
    # warned about Enum.__enum_values__ (gradient shapes, layer modes, filter choices).
    offenders = [
        f"{path.relative_to(ROOT)}: {call}"
        for path in python_files()
        for call in deprecated_calls(path.read_text(encoding="utf-8"))
    ]

    assert offenders == []


def test_deprecated_call_guard_fires():
    source = (
        "layer.curves_spline(channel, [0.0, 0.0, 1.0, 1.0])\n"
        "layer.invert(False)\n"
        "Gimp.Selection.invert(image)\n"
        "merge_gimp_filter(layer, 'gimp:levels', {})\n"
        "modes = Gimp.LayerMode.__enum_values__\n"
        "modes = list(Gimp.LayerMode)\n"
    )

    assert deprecated_calls(source) == [
        "layer.curves_spline(channel, [0.0, 0.0, 1.0, 1.0])",
        "layer.invert(False)",
        "Gimp.LayerMode.__enum_values__",
    ]


# One helper per job in the bridge: the quality check found the same check written
# out by hand several times, each with its own wording (and one hard-coded limit).
# Who may do the job itself; everyone else calls that helper.
ONLY_CALLED_BY = {
    "file_save": {"save_file", "handle_export_preview"},  # the preview also deletes a bad file
    "get_close_matches": {"close_names"},
}


def functions_reading_key(source: str, key: str) -> set[str]:
    """Top-level functions that read `args.get("<key>")` themselves."""
    return {
        function.name
        for function in ast.parse(source).body
        if isinstance(function, ast.FunctionDef)
        for node in ast.walk(function)
        if isinstance(node, ast.Call)
        and called_name(node) == "get"
        and node.args
        and isinstance(node.args[0], ast.Constant)
        and node.args[0].value == key
    }


def helper_bypasses(source: str) -> set[str]:
    """`function: call` for every call that should have gone through the shared helper."""
    bypasses = {
        f"{function}: {call}"
        for call, allowed in ONLY_CALLED_BY.items()
        for function in functions_calling(source, call) - allowed
    }
    # true/false arguments go through read_flag (same refusal for a string "true")
    return bypasses | {f"{f}: overwrite" for f in functions_reading_key(source, "overwrite")}


def test_the_bridge_uses_its_shared_helpers():
    assert helper_bypasses(bridge_source()) == set()


def test_shared_helper_guard_fires():
    source = (
        "def handle_export_image(args):\n"
        "    Gimp.file_save(mode, image, file, None)\n"
        "    if args.get('overwrite') is not True: pass\n"
        "def find_font(name):\n"
        "    difflib.get_close_matches(name, names)\n"
        "def save_file(image, path):\n"
        "    Gimp.file_save(mode, image, file, None)\n"
    )

    assert helper_bypasses(source) == {
        "handle_export_image: file_save",
        "handle_export_image: overwrite",
        "find_font: get_close_matches",
    }
