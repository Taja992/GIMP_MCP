r"""Check that the GIMP 3.2 API calls our tools will rely on work as expected.

Runs *inside* GIMP, headless (no window), using GIMP's batch mode.
From the repo root in PowerShell:

    & "$env:LOCALAPPDATA\Programs\GIMP 3\bin\gimp-console-3.exe" -i `
        --batch-interpreter=python-fu-eval `
        -b "import runpy; runpy.run_path(r'$PWD\experiments\verify_gimp_api.py', run_name='__main__')" `
        --quit

Prints PASS/FAIL for each check and writes experiments/out/verify_result.png
(a blurred red square on white).
"""

import struct
import traceback
from collections.abc import Callable
from pathlib import Path

import gi

# Pick the API versions *before* importing them.
gi.require_version("Gimp", "3.0")
gi.require_version("Gegl", "0.4")
gi.require_version("Babl", "0.1")
from gi.repository import Babl, Gegl, Gimp, Gio  # noqa: E402  (must follow require_version)

OUT_DIR = Path(__file__).resolve().parent / "out"
SIZE = 256

# GEGL operations that later tools plan to use (filters, texture generators).
WANTED_GEGL_OPS = [
    "gegl:gaussian-blur",
    "gegl:tile-seamless",
    "gegl:normal-map",
    "gegl:perlin-noise",
    "gegl:simplex-noise",
    "gegl:cell-noise",
    "gegl:plasma",
]


def make_image() -> tuple[Gimp.Image, Gimp.Layer]:
    """Create a white RGB image with one layer, using the direct object API."""
    image = Gimp.Image.new(SIZE, SIZE, Gimp.ImageBaseType.RGB)
    layer = Gimp.Layer.new(
        image, "Background", SIZE, SIZE, Gimp.ImageType.RGB_IMAGE, 100.0, Gimp.LayerMode.NORMAL
    )
    image.insert_layer(layer, None, 0)
    layer.fill(Gimp.FillType.WHITE)
    return image, layer


def fill_square_via_pdb(image: Gimp.Image, layer: Gimp.Layer) -> str:
    """Fill a red square using the generic PDB pattern: look up, configure, run."""
    image.select_rectangle(Gimp.ChannelOps.REPLACE, 64, 64, 128, 128)
    Gimp.context_set_foreground(Gegl.Color.new("#ff0000"))

    procedure = Gimp.get_pdb().lookup_procedure("gimp-drawable-edit-fill")
    if procedure is None:
        raise RuntimeError("procedure 'gimp-drawable-edit-fill' not found")
    config = procedure.create_config()
    config.set_property("drawable", layer)
    config.set_property("fill-type", Gimp.FillType.FOREGROUND)
    result = procedure.run(config)

    Gimp.Selection.none(image)
    status = result.index(0)  # first return value is always the status
    if status != Gimp.PDBStatusType.SUCCESS:
        raise RuntimeError(f"procedure returned {status}")
    return f"status {status.value_nick}"


def blur_via_gegl(layer: Gimp.Layer) -> str:
    """Apply a GEGL filter with DrawableFilter and bake it into the layer."""
    blur = Gimp.DrawableFilter.new(layer, "gegl:gaussian-blur", "Blur")
    config = blur.get_config()
    config.set_property("std-dev-x", 12.0)
    config.set_property("std-dev-y", 12.0)
    layer.merge_filter(blur)  # merge = apply permanently (append = keep it editable)
    return "gaussian blur merged"


def find_png_export() -> str:
    """Find PNG export's PDB name in 3.2 and list its argument names."""
    pdb = Gimp.get_pdb()
    for name in ("file-png-export", "file-png-save"):
        if pdb.procedure_exists(name):
            procedure = pdb.lookup_procedure(name)
            arguments = [spec.name for spec in procedure.get_arguments()]
            return f"{name}({', '.join(arguments)})"
    raise RuntimeError("no PNG export procedure found")


def export_png(image: Gimp.Image) -> str:
    """Export with Gimp.file_save, which picks the format from the file extension."""
    OUT_DIR.mkdir(exist_ok=True)
    path = OUT_DIR / "verify_result.png"
    file = Gio.File.new_for_path(str(path))
    if not Gimp.file_save(Gimp.RunMode.NONINTERACTIVE, image, file, None):
        raise RuntimeError("file_save returned False")
    return f"wrote {path}"


def png_size(path: Path) -> tuple[int, int]:
    """Read width and height from a PNG file's header (bytes 16-24)."""
    header = path.read_bytes()[:24]
    return struct.unpack(">II", header[16:24])


def export_preview_copy(image: Gimp.Image) -> str:
    """Export visible layers via a duplicate, full size, leaving the original untouched.

    Without resize_to_image_size() the merged layer only covers the visible
    content (e.g. 50x50 instead of 256x256 when the background is hidden).
    """
    top = Gimp.Layer.new(
        image, "top", 100, 100, Gimp.ImageType.RGBA_IMAGE, 100.0, Gimp.LayerMode.NORMAL
    )
    image.insert_layer(top, None, 0)
    top.set_offsets(SIZE - 50, SIZE - 50)  # half off the canvas
    background = image.get_layers()[1]
    background.set_visible(False)
    layers_before = len(image.get_layers())

    copy = image.duplicate()
    try:
        merged = copy.merge_visible_layers(Gimp.MergeType.CLIP_TO_IMAGE)
        merged.resize_to_image_size()
        path = OUT_DIR / "verify_preview.png"
        if not Gimp.file_save(
            Gimp.RunMode.NONINTERACTIVE, copy, Gio.File.new_for_path(str(path)), None
        ):
            raise RuntimeError("file_save returned False")
    finally:
        copy.delete()

    background.set_visible(True)
    if png_size(path) != (SIZE, SIZE):
        raise RuntimeError(f"preview is {png_size(path)}, expected {(SIZE, SIZE)}")
    if len(image.get_layers()) != layers_before:
        raise RuntimeError("the original image was changed")
    return f"{SIZE}x{SIZE} preview, original untouched"


def check_image_lookup(image: Gimp.Image) -> str:
    """get_images() lists newest first; get_by_id() needs is_valid() for unknown ids."""
    newer = Gimp.Image.new(8, 8, Gimp.ImageBaseType.RGB)
    try:
        if Gimp.get_images()[0].get_id() != newer.get_id():
            raise RuntimeError("get_images() is not newest first")
    finally:
        newer.delete()
    missing = Gimp.Image.get_by_id(99999)
    if missing is not None and missing.is_valid():
        raise RuntimeError("get_by_id(99999) looks valid")
    return "newest first; unknown id -> object with is_valid() False"


def check_color_strings() -> str:
    """Hex colors parse; unknown names silently become see-through cyan (no error)."""
    cyan_fallback = (0.0, 1.0, 1.0, 0.67)

    def rgba(text: str) -> tuple[float, ...]:
        return tuple(round(value, 2) for value in Gegl.Color.new(text).get_rgba())

    if rgba("#ff0000") != (1.0, 0.0, 0.0, 1.0):
        raise RuntimeError(f"#ff0000 gave {rgba('#ff0000')}")
    if rgba("#ff000080") != (1.0, 0.0, 0.0, 0.5):
        raise RuntimeError(f"#ff000080 gave {rgba('#ff000080')}")
    unknown = ["orange", "grey", "cyan", "ffa500"]  # in a list, so no literal name is passed
    not_cyan = [name for name in unknown if rgba(name) != cyan_fallback]
    if not_cyan:
        raise RuntimeError(f"no longer turn into cyan (GEGL changed?): {not_cyan}")
    return "hex parses; unknown names -> transparent cyan, no error"


def check_image_state_calls() -> str:
    """The calls get_image_state uses: groups, offsets, selection bounds, color -> hex."""
    image = Gimp.Image.new(300, 200, Gimp.ImageBaseType.RGB)
    try:
        group = Gimp.GroupLayer.new(image, "Group")
        image.insert_layer(group, None, 0)
        layer = Gimp.Layer.new(
            image, "Inner", 100, 80, Gimp.ImageType.RGBA_IMAGE, 75.0, Gimp.LayerMode.MULTIPLY
        )
        image.insert_layer(layer, group, 0)
        layer.set_offsets(40, 30)
        if not group.is_group() or [c.get_name() for c in group.get_children()] != ["Inner"]:
            raise RuntimeError("group children not as expected")
        if tuple(layer.get_offsets()) != (True, 40, 30):  # (ok, x, y)
            raise RuntimeError(f"offsets gave {tuple(layer.get_offsets())}")
        image.select_rectangle(Gimp.ChannelOps.REPLACE, 10, 20, 50, 60)
        if tuple(Gimp.Selection.bounds(image)) != (True, True, 10, 20, 60, 80):
            raise RuntimeError(f"bounds gave {tuple(Gimp.Selection.bounds(image))}")
        color = Gegl.Color.new("#ffa500")
        data = bytes(color.get_bytes(Babl.format("R'G'B'A u8")).get_data())
        if data.hex() != "ffa500ff":
            raise RuntimeError(f"color bytes gave {data.hex()}")
    finally:
        image.delete()
    return "groups, offsets (ok, x, y), bounds (ok, non_empty, x1, y1, x2, y2), exact hex"


def check_layer_alone() -> str:
    """Layer.new_from_drawable copies one layer (or a whole group) into another image."""
    image = Gimp.Image.new(300, 200, Gimp.ImageBaseType.RGB)
    alone = Gimp.Image.new(300, 200, Gimp.ImageBaseType.RGB)
    try:
        group = Gimp.GroupLayer.new(image, "Group")
        image.insert_layer(group, None, 0)
        inner = Gimp.Layer.new(
            image, "Inner", 50, 40, Gimp.ImageType.RGBA_IMAGE, 30.0, Gimp.LayerMode.MULTIPLY
        )
        image.insert_layer(inner, group, 0)
        inner.set_offsets(250, 180)  # partly off the canvas
        inner.set_visible(False)

        copy = Gimp.Layer.new_from_drawable(inner, alone)
        alone.insert_layer(copy, None, 0)
        if tuple(copy.get_offsets()) != (True, 250, 180):
            raise RuntimeError(f"copy offsets {tuple(copy.get_offsets())}")
        group_copy = Gimp.Layer.new_from_drawable(group, alone)
        alone.insert_layer(group_copy, None, 0)  # a layer left outside an image leaks
        if not group_copy.is_group() or len(group_copy.get_children()) != 1:
            raise RuntimeError("group copy lost its children")
        if inner.get_visible() or len(image.get_layers()) != 1:
            raise RuntimeError("the original image was changed")
    finally:
        alone.delete()
        image.delete()
    return "keeps offsets (even off-canvas); groups keep children; original untouched"


def check_new_canvas() -> str:
    """What create_canvas does, checked on a color fill and a transparent fill.

    The user's colors stay unchanged; the setup leaves no undo step or unsaved mark.
    """
    Gimp.context_set_foreground(Gegl.Color.new("#123456"))
    images = []
    try:
        for background, image_type, fill_type, expected in [
            ("#ff8000", Gimp.ImageType.RGB_IMAGE, Gimp.FillType.FOREGROUND, "ff8000ff"),
            ("transparent", Gimp.ImageType.RGBA_IMAGE, Gimp.FillType.TRANSPARENT, "00000000"),
        ]:
            image = Gimp.Image.new(40, 30, Gimp.ImageBaseType.RGB)
            images.append(image)
            image.undo_disable()  # setting up a new image isn't an undo step
            layer = Gimp.Layer.new(
                image, "Background", 40, 30, image_type, 100.0, Gimp.LayerMode.NORMAL
            )
            image.insert_layer(layer, None, 0)
            Gimp.context_push()  # save the user's colors; pop puts them back
            try:
                if background != "transparent":
                    Gimp.context_set_foreground(Gegl.Color.new(background))
                layer.fill(fill_type)
            finally:
                Gimp.context_pop()
            image.undo_enable()
            image.clean_all()  # a fresh canvas has nothing to save yet

            got = color_hex(layer.get_pixel(5, 5))
            if got != expected:
                raise RuntimeError(f"{background}: pixel {got}, expected {expected}")
            if not image.undo_is_enabled() or image.is_dirty():
                raise RuntimeError(f"{background}: undo off or image marked unsaved")
        user_color = color_hex(Gimp.context_get_foreground())
        if user_color != "123456ff":
            raise RuntimeError(f"user's foreground changed to {user_color}")
    finally:
        for image in images:
            image.delete()
    return "color + transparent fills right; user's colors kept; clean, undo back on"


def color_hex(color: Gegl.Color) -> str:
    """A color as 'rrggbbaa' (sRGB, 0-255)."""
    return bytes(color.get_bytes(Babl.format("R'G'B'A u8")).get_data()).hex()


def check_gegl_ops() -> str:
    """Report which of the GEGL operations we plan to use are available."""
    missing = [op for op in WANTED_GEGL_OPS if not Gegl.has_operation(op)]
    if missing:
        raise RuntimeError(f"missing: {', '.join(missing)}")
    return f"all {len(WANTED_GEGL_OPS)} available"


def run_check(name: str, check: Callable[[], str]) -> bool:
    """Run one check, print PASS/FAIL, and keep going even if it crashes."""
    try:
        detail = check()
    except Exception:
        print(f"FAIL  {name}\n{traceback.format_exc()}")
        return False
    print(f"PASS  {name}: {detail}")
    return True


def main() -> None:
    """Run every check in order; later ones build on the image from earlier ones."""
    Gegl.init(None)
    image, layer = make_image()

    checks: list[tuple[str, Callable[[], str]]] = [
        ("PDB call", lambda: fill_square_via_pdb(image, layer)),
        ("GEGL filter", lambda: blur_via_gegl(layer)),
        ("PNG export name", find_png_export),
        ("Export to file", lambda: export_png(image)),
        ("GEGL operations", check_gegl_ops),
        ("Preview export", lambda: export_preview_copy(image)),
        ("Image lookup", lambda: check_image_lookup(image)),
        ("Color strings", check_color_strings),
        ("Image state calls", check_image_state_calls),
        ("One layer alone", check_layer_alone),
        ("New canvas", check_new_canvas),
    ]
    results = [run_check(name, check) for name, check in checks]

    image.delete()
    print(f"\n{sum(results)}/{len(results)} checks passed")


if __name__ == "__main__":
    main()
