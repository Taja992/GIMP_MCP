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

import math
import statistics
import struct
import traceback
import warnings
from collections.abc import Callable
from pathlib import Path

import gi

# Pick the API versions *before* importing them.
gi.require_version("Gimp", "3.0")
gi.require_version("Gegl", "0.4")
gi.require_version("Babl", "0.1")
from gi.repository import Babl, Gegl, Gimp, Gio, GObject  # noqa: E402  (must follow require_version)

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
    "gegl:noise-solid",
    "gegl:tile",  # with buffer-source, crop and write-buffer: the tile trick (check_edges)
    "gegl:buffer-source",
    "gegl:crop",
    "gegl:write-buffer",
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


def opaque_rows(layer: Gimp.Layer, x: int) -> list[int]:
    """The y values in column x where the layer has any paint."""
    return [y for y in range(layer.get_height()) if color_hex(layer.get_pixel(x, y))[6:] != "00"]


def check_draw_shapes() -> str:
    """What draw_shape does: new layers, outline inside the box, a path line, width in px.

    The user's selection is saved first and must come back unchanged.
    """
    image = Gimp.Image.new(200, 100, Gimp.ImageBaseType.RGB)
    try:
        layers = []
        for _ in range(2):
            layer = Gimp.Layer.new(
                image, "ellipse", 200, 100, Gimp.ImageType.RGBA_IMAGE, 100.0, Gimp.LayerMode.NORMAL
            )
            image.insert_layer(layer, None, 0)
            layers.append(layer)
        names = [layer.get_name() for layer in layers]
        if names != ["ellipse", "ellipse #1"] or color_hex(layers[0].get_pixel(1, 1)) != "00000000":
            raise RuntimeError(f"names {names} or new layer not empty")
        shape, line = layers

        image.select_rectangle(Gimp.ChannelOps.REPLACE, 5, 5, 10, 10)  # the user's selection
        saved = Gimp.Selection.save(image)
        Gimp.context_push()
        try:
            Gimp.context_set_antialias(True)
            Gimp.context_set_line_width_unit(Gimp.Unit.pixel())
            Gimp.context_set_line_width(4.0)
            Gimp.context_set_stroke_method(Gimp.StrokeMethod.LINE)
            Gimp.context_set_foreground(Gegl.Color.new("#ff0000"))
            image.select_ellipse(Gimp.ChannelOps.REPLACE, 20, 10, 60, 60)
            shape.edit_fill(Gimp.FillType.FOREGROUND)
            Gimp.context_set_foreground(Gegl.Color.new("#0000ff"))
            image.select_ellipse(Gimp.ChannelOps.REPLACE, 22, 12, 56, 56)  # inset by width / 2
            shape.edit_stroke_selection()
            rows = opaque_rows(shape, 50)
            if (rows[0], rows[-1]) != (10, 69) or color_hex(shape.get_pixel(50, 40)) != "ff0000ff":
                raise RuntimeError(f"ellipse spans rows {rows[0]}-{rows[-1]}, not 10-69")

            image.select_polygon(Gimp.ChannelOps.REPLACE, [120.0, 10.0, 190.0, 10.0, 155.0, 80.0])
            if tuple(Gimp.Selection.bounds(image)) != (True, True, 120, 10, 190, 80):
                raise RuntimeError(f"polygon bounds {tuple(Gimp.Selection.bounds(image))}")

            Gimp.Selection.none(image)  # a path stroke ignores the selection only if none
            path = Gimp.Path.new(image, "line")
            image.insert_path(path, None, 0)
            points = [10.0, 50.0, 190.0, 50.0]
            anchors = [
                v for x, y in zip(points[::2], points[1::2], strict=True) for v in (x, y) * 3
            ]
            path.stroke_new_from_points(Gimp.PathStrokeType.BEZIER, anchors, False)
            line.edit_stroke_item(path)
            image.remove_path(path)
            if opaque_rows(line, 100) != [48, 49, 50, 51]:
                raise RuntimeError(f"4 px line covers rows {opaque_rows(line, 100)}")
        finally:
            Gimp.context_pop()
        image.select_item(Gimp.ChannelOps.REPLACE, saved)
        image.remove_channel(saved)
        if tuple(Gimp.Selection.bounds(image)) != (True, True, 5, 5, 15, 15):
            raise RuntimeError("the user's selection was not restored")
        if image.get_channels():
            raise RuntimeError("the saved selection channel was left behind")
    finally:
        image.delete()
    return "names get #1; outline inside the box; 4 px line = 4 rows; selection restored"


def check_curve_path() -> str:
    """Curves for draw_shape: the control point order, and a path as a selection.

    Control points are (handle before, anchor, handle after) per anchor; a closed
    path becomes a selection that can be filled.
    """
    image = Gimp.Image.new(200, 100, Gimp.ImageBaseType.RGB)
    try:
        layer = Gimp.Layer.new(
            image, "curve", 200, 100, Gimp.ImageType.RGBA_IMAGE, 100.0, Gimp.LayerMode.NORMAL
        )
        image.insert_layer(layer, None, 0)
        path = Gimp.Path.new(image, "curve")
        image.insert_path(path, None, 0)
        # Anchors (10, 90) and (190, 90); the handle after the first and the handle
        # before the second both pulled up to y = 10. A cubic curve's middle is then
        # at y = (90 + 3 * 10 + 3 * 10 + 90) / 8 = 30.
        controls = [10.0, 90.0, 10.0, 90.0, 10.0, 10.0, 190.0, 10.0, 190.0, 90.0, 190.0, 90.0]
        path.stroke_new_from_points(Gimp.PathStrokeType.BEZIER, controls, False)
        Gimp.context_push()
        try:
            Gimp.context_set_line_width_unit(Gimp.Unit.pixel())
            Gimp.context_set_line_width(2.0)
            Gimp.context_set_stroke_method(Gimp.StrokeMethod.LINE)
            layer.edit_stroke_item(path)
        finally:
            Gimp.context_pop()
        if opaque_rows(layer, 100) not in ([29, 30], [30, 31], [29, 30, 31]):
            raise RuntimeError(f"curve middle at rows {opaque_rows(layer, 100)}, not ~30")
        image.select_item(Gimp.ChannelOps.REPLACE, path)  # the path closes itself
        if tuple(Gimp.Selection.bounds(image)) != (True, True, 10, 30, 190, 90):
            raise RuntimeError(f"path selection bounds {tuple(Gimp.Selection.bounds(image))}")
        image.remove_path(path)
    finally:
        image.delete()
    return "order is (before, anchor, after); curve middle at y 30; path -> selection works"


def new_rgba_image(width: int, height: int) -> tuple[Gimp.Image, Gimp.Layer]:
    """A transparent RGBA image with one layer (new RGBA layers start transparent)."""
    image = Gimp.Image.new(width, height, Gimp.ImageBaseType.RGB)
    layer = Gimp.Layer.new(
        image, "Layer", width, height, Gimp.ImageType.RGBA_IMAGE, 100.0, Gimp.LayerMode.NORMAL
    )
    image.insert_layer(layer, None, 0)
    return image, layer


def selection_bounds(image: Gimp.Image) -> tuple[int, int, int, int] | None:
    """The selection box as (x1, y1, x2, y2), or None when nothing is selected."""
    _, non_empty, x1, y1, x2, y2 = Gimp.Selection.bounds(image)
    return (x1, y1, x2, y2) if non_empty else None


def check_files() -> str:
    """What open_image/export_image rely on: save merges layers, bad input is quiet."""
    image, _ = new_rgba_image(20, 10)
    top = Gimp.Layer.new(
        image, "Top", 20, 10, Gimp.ImageType.RGBA_IMAGE, 100.0, Gimp.LayerMode.NORMAL
    )
    image.insert_layer(top, None, 0)
    path = OUT_DIR / "verify_files.png"
    try:
        OUT_DIR.mkdir(exist_ok=True)
        path.unlink(missing_ok=True)
        if not Gimp.file_save(
            Gimp.RunMode.NONINTERACTIVE, image, Gio.File.new_for_path(str(path)), None
        ):
            raise RuntimeError("file_save of a 2-layer PNG returned False")
        bad = OUT_DIR / "verify_files.nope"
        if Gimp.file_save(
            Gimp.RunMode.NONINTERACTIVE, image, Gio.File.new_for_path(str(bad)), None
        ):
            raise RuntimeError("file_save with an unknown extension returned True")
        loaded = Gimp.file_load(Gimp.RunMode.NONINTERACTIVE, Gio.File.new_for_path(str(path)))
        try:
            size = (loaded.get_width(), loaded.get_height(), len(loaded.get_layers()))
            if size != (20, 10, 1):
                raise RuntimeError(f"loaded PNG is {size}, expected (20, 10, 1)")
        finally:
            loaded.delete()
        missing = Gimp.file_load(
            Gimp.RunMode.NONINTERACTIVE, Gio.File.new_for_path(str(OUT_DIR / "no_such_file.png"))
        )
        if missing is not None and missing.is_valid():
            raise RuntimeError("file_load of a missing file returned an image")
    finally:
        image.delete()
    return "PNG save merges 2 layers into 1; unknown extension -> False; missing file -> no image"


def check_selections() -> str:
    """What select_region/select_by_color rely on: boxes, invert, color and contiguous picks."""
    image, layer = new_rgba_image(40, 40)
    try:
        image.select_rectangle(Gimp.ChannelOps.REPLACE, 10, 10, 10, 10)
        Gimp.context_set_foreground(Gegl.Color.new("#ff0000"))
        layer.edit_fill(Gimp.FillType.FOREGROUND)  # a red square at 10..20
        got = selection_bounds(image)
        if got != (10, 10, 20, 20):
            raise RuntimeError(f"rectangle bounds {got}")
        image.select_ellipse(Gimp.ChannelOps.ADD, 30, 30, 5, 5)
        if selection_bounds(image) != (10, 10, 35, 35):
            raise RuntimeError(f"add ellipse bounds {selection_bounds(image)}")
        Gimp.Selection.none(image)
        if selection_bounds(image) is not None:
            raise RuntimeError("none left a selection")
        Gimp.context_set_sample_threshold_int(15)
        Gimp.context_set_sample_merged(True)
        image.select_color(Gimp.ChannelOps.REPLACE, layer, Gegl.Color.new("#ff0000"))
        if selection_bounds(image) != (10, 10, 20, 20):
            raise RuntimeError(f"select_color bounds {selection_bounds(image)}")
        image.select_contiguous_color(Gimp.ChannelOps.REPLACE, layer, 15.0, 15.0)
        if selection_bounds(image) != (10, 10, 20, 20):
            raise RuntimeError(f"contiguous bounds {selection_bounds(image)}")
        Gimp.Selection.invert(image)
        if selection_bounds(image) != (0, 0, 40, 40):
            raise RuntimeError(f"invert bounds {selection_bounds(image)}")
    finally:
        image.delete()
    return "rect/ellipse/add/none boxes right; color + contiguous pick the red square; invert works"


def check_transforms() -> str:
    """What transform_layer/resize_canvas rely on: scale center, crop offsets, rotate growth."""
    image, layer = new_rgba_image(100, 100)
    try:
        Gimp.Layer.resize(
            layer, 40, 20, -10, -10
        )  # crop to 40x20 at (10, 10): offsets are old - new
        if (layer.get_width(), layer.get_height(), layer.get_offsets()[1:]) != (40, 20, (10, 10)):
            raise RuntimeError(
                f"crop gave {layer.get_width()}x{layer.get_height()} at {layer.get_offsets()[1:]}"
            )
        layer.scale(80, 40, True)  # local origin: keeps the center, so the top-left moves
        if layer.get_offsets()[1:] != (-10, 0):
            raise RuntimeError(f"scale about the center put the layer at {layer.get_offsets()[1:]}")
        layer.set_offsets(10, 10)
        Gimp.context_set_transform_resize(Gimp.TransformResize.ADJUST)
        rotated = layer.transform_rotate(math.pi / 2, True, 0.0, 0.0)
        if (rotated.get_width(), rotated.get_height()) != (40, 80):
            raise RuntimeError(f"90 deg rotate gave {rotated.get_width()}x{rotated.get_height()}")
        image.resize(120, 110, 10, 5)  # canvas grows; layers move by the offset, keep their size
        if (image.get_width(), image.get_height()) != (120, 110):
            raise RuntimeError("canvas resize didn't take")
        if (rotated.get_width(), rotated.get_height()) != (40, 80):
            raise RuntimeError("canvas resize changed the layer size")
    finally:
        image.delete()
    return "crop offsets old-new; scale keeps the center; 90 deg rotate swaps sides; canvas resize keeps layers"


def check_text() -> str:
    """What add_text relies on: font lookup, a text layer, a fixed box."""
    if Gimp.Font.get_by_name("No Such Font 123") is not None:
        raise RuntimeError("an unknown font name returned a font")
    font = Gimp.Font.get_by_name("Sans-serif")
    if font is None:
        raise RuntimeError("'Sans-serif' not found")
    image, _ = new_rgba_image(300, 100)
    try:
        layer = Gimp.TextLayer.new(image, "Hello", font, 32.0, Gimp.Unit.pixel())
        image.insert_layer(layer, None, 0)
        layer.set_color(Gegl.Color.new("#ff0000"))
        layer.set_justification(Gimp.TextJustification.CENTER)
        auto = (layer.get_width(), layer.get_height())
        layer.resize(200.0, 80.0)
        if (layer.get_width(), layer.get_height()) != (200, 80):
            raise RuntimeError(f"text box resize gave {layer.get_width()}x{layer.get_height()}")
        if layer.get_text() != "Hello" or color_hex(layer.get_color()) != "ff0000ff":
            raise RuntimeError("text or color didn't stick")
        layer.set_offsets(20, 10)
        Gimp.Layer.resize(layer, 30, 20, -5, -5)  # layer.resize takes only 2 args on text
        if (layer.get_width(), layer.get_height(), layer.get_offsets()[1:]) != (30, 20, (25, 15)):
            raise RuntimeError("Gimp.Layer.resize didn't crop the text layer")
    finally:
        image.delete()
    return f"unknown font -> None; text layer {auto[0]}x{auto[1]}, box resize 200x80; color kept; Gimp.Layer.resize crops text"


def check_fill() -> str:
    """What fill relies on: edit_fill/edit_clear follow the selection; clear needs alpha."""
    image = Gimp.Image.new(40, 40, Gimp.ImageBaseType.RGB)
    try:
        flat = Gimp.Layer.new(
            image, "Flat", 40, 40, Gimp.ImageType.RGB_IMAGE, 100.0, Gimp.LayerMode.NORMAL
        )
        image.insert_layer(flat, None, 0)
        Gimp.context_set_foreground(Gegl.Color.new("#00ff00"))
        flat.edit_fill(Gimp.FillType.FOREGROUND)  # nothing selected: the whole layer
        if color_hex(flat.get_pixel(39, 39)) != "00ff00ff":
            raise RuntimeError("fill without a selection didn't cover the layer")
        image.select_rectangle(Gimp.ChannelOps.REPLACE, 10, 10, 10, 10)
        Gimp.context_set_foreground(Gegl.Color.new("#ff000080"))  # half see-through red
        flat.edit_fill(Gimp.FillType.FOREGROUND)
        inside, outside = color_hex(flat.get_pixel(15, 15)), color_hex(flat.get_pixel(5, 5))
        if inside == "00ff00ff" or outside != "00ff00ff":
            raise RuntimeError(f"selection fill: inside {inside}, outside {outside}")
        Gimp.context_set_background(Gegl.Color.new("#0000ff"))
        flat.edit_clear()  # no alpha: clearing paints the background color
        no_alpha = color_hex(flat.get_pixel(15, 15))
        if no_alpha != "0000ffff":
            raise RuntimeError(f"clear without alpha gave {no_alpha}, expected background blue")
        see = Gimp.Layer.new(
            image, "See", 40, 40, Gimp.ImageType.RGBA_IMAGE, 100.0, Gimp.LayerMode.NORMAL
        )
        image.insert_layer(see, None, 0)
        Gimp.context_push()
        Gimp.context_set_opacity(50.0)  # the color's own alpha is ignored; opacity counts
        see.edit_fill(Gimp.FillType.FOREGROUND)
        Gimp.context_pop()
        if color_hex(see.get_pixel(15, 15)) != "ff000080":
            raise RuntimeError(f"50% opacity fill gave {color_hex(see.get_pixel(15, 15))}")
        flat.add_alpha()
        flat.edit_clear()
        cleared = color_hex(flat.get_pixel(15, 15))
        if cleared[6:] != "00" or color_hex(flat.get_pixel(5, 5)) != "00ff00ff":
            raise RuntimeError(f"clear with alpha gave {cleared} inside")
    finally:
        image.delete()
    return "fill follows the selection; color alpha ignored, opacity 50 -> 80; clear needs alpha"


def check_layers() -> str:
    """What the layer tools rely on: positions, copies, merge down's silent failure."""
    image, bottom = new_rgba_image(50, 50)
    try:
        bottom.set_name("bottom")
        top = Gimp.Layer.new(
            image, "top", 50, 50, Gimp.ImageType.RGBA_IMAGE, 100.0, Gimp.LayerMode.NORMAL
        )
        image.insert_layer(top, None, 0)
        middle = Gimp.Layer.new(
            image, "middle", 50, 50, Gimp.ImageType.RGBA_IMAGE, 100.0, Gimp.LayerMode.NORMAL
        )
        image.insert_layer(middle, None, image.get_item_position(bottom))  # right above bottom
        names = [layer.get_name() for layer in image.get_layers()]
        if names != ["top", "middle", "bottom"]:
            raise RuntimeError(f"insert above gave {names}")
        image.reorder_item(bottom, None, 0)
        if image.get_layers()[0].get_name() != "bottom":
            raise RuntimeError("reorder_item to 0 didn't move it to the top")
        copy = top.copy()
        image.insert_layer(copy, None, image.get_item_position(top))
        if copy.get_name() != "top copy" or image.get_item_position(copy) + 1 != (
            image.get_item_position(top)
        ):
            raise RuntimeError(f"copy is {copy.get_name()!r} at {image.get_item_position(copy)}")
        lowest = image.get_layers()[-1]
        if image.merge_down(lowest, Gimp.MergeType.EXPAND_AS_NECESSARY) is not None:
            raise RuntimeError("merge_down on the bottom layer returned a layer")
        merged = image.merge_down(copy, Gimp.MergeType.EXPAND_AS_NECESSARY)
        if merged is None or merged.get_name() != "top":
            raise RuntimeError("merge_down didn't keep the lower layer's name")
        Gimp.context_push()
        Gimp.context_set_paint_mode(Gimp.LayerMode.MULTIPLY)
        Gimp.context_pop()
        if Gimp.context_get_paint_mode() == Gimp.LayerMode.MULTIPLY:
            raise RuntimeError("context_pop didn't restore the paint mode")
    finally:
        image.delete()
    return "insert above, reorder, 'x copy' above; bottom merge_down -> None, no error"


def check_gradient() -> str:
    """What draw_gradient relies on: a temporary gradient with our colors, alpha kept."""
    image, layer = new_rgba_image(10, 101)
    gradient = Gimp.Gradient.new("gimp-mcp verify")
    try:
        gradient.segment_range_split_uniform(0, 0, 2)
        colors = ["#ff0000", "#00ff00", "#0000ff80"]
        for index in range(2):
            gradient.segment_set_left_color(index, Gegl.Color.new(colors[index]))
            gradient.segment_set_right_color(index, Gegl.Color.new(colors[index + 1]))
        Gimp.context_push()
        Gimp.context_set_gradient(gradient)
        Gimp.context_set_opacity(100.0)
        layer.edit_gradient_fill(
            Gimp.GradientType.LINEAR, 0.0, False, 1, 0.0, False, 0.0, 0.0, 0.0, 100.0
        )
        Gimp.context_pop()
        ends = color_hex(layer.get_pixel(5, 0)), color_hex(layer.get_pixel(5, 100))
        if ends[0][:2] < "f0" or ends[1] != "0000ff80":
            raise RuntimeError(f"gradient ends {ends}")
        shapes = [shape.value_nick for shape in Gimp.GradientType]
        if len(shapes) != 11 or "radial" not in shapes:
            raise RuntimeError(f"gradient shapes changed: {shapes}")
    finally:
        gradient.delete()
        image.delete()
    if Gimp.Gradient.get_by_name("gimp-mcp verify") is not None:
        raise RuntimeError("the temporary gradient is still there")
    return f"custom 3-color gradient, ends {ends[0]} / {ends[1]} (alpha kept); 11 shapes; deleted"


def gray_layer(level: str, size: int = 20) -> tuple[Gimp.Image, Gimp.Layer]:
    """A size x size image whose one layer is filled with the gray '#xxxxxx'."""
    image, layer = new_rgba_image(size, size)
    Gimp.context_push()
    Gimp.context_set_foreground(Gegl.Color.new(level))
    layer.fill(Gimp.FillType.FOREGROUND)
    Gimp.context_pop()
    return image, layer


def run_filter(layer: Gimp.Layer, operation: str, settings: dict[str, object]) -> None:
    """Merge one filter into the layer (what the bridge's merge_gimp_filter does)."""
    drawable_filter = Gimp.DrawableFilter.new(layer, operation, operation)
    config = drawable_filter.get_config()
    for key, value in settings.items():
        config.set_property(key, value)
    layer.merge_filter(drawable_filter)


def check_adjustments() -> str:
    """What adjust_colors relies on: GIMP's color filters, their settings and scales.

    The matching Drawable methods are deprecated in 3.2. Each filter gave the same
    pixels as the method it replaces (checked once, side by side; see GIMP_API.md).
    """
    image, layer = gray_layer("#808080")
    value = Gimp.HistogramChannel.VALUE
    try:
        run_filter(layer, "gimp:brightness-contrast", {"brightness": 0.5, "contrast": 0.0})
        brighter = color_hex(layer.get_pixel(5, 5))
        if brighter[:2] <= "80":
            raise RuntimeError(f"brightness 0.5 gave {brighter}")
        run_filter(layer, "gegl:invert-gamma", {})
        levels = {"trc": Gimp.TRCType.LINEAR, "channel": value, "gamma": 2.0}
        run_filter(layer, "gimp:levels", levels)
        curve = Gimp.Curve.new()
        for x, y in ((0.0, 0.0), (0.5, 0.65), (1.0, 1.0)):
            curve.add_point(x, y)
        run_filter(layer, "gimp:curves", {"trc": Gimp.TRCType.NON_LINEAR, "curve": curve})
        run_filter(layer, "gegl:shadows-highlights", {"shadows": 50.0, "highlights": -50.0})
        hue_sat = {"range": Gimp.HueRange.ALL, "hue": 30 / 180, "saturation": 0.2}
        run_filter(layer, "gimp:hue-saturation", hue_sat)
        balance = {"range": Gimp.TransferMode.MIDTONES, "cyan-red": 0.2, "yellow-blue": -0.2}
        run_filter(layer, "gimp:color-balance", balance)
        tint = Gegl.Color.new("#000000")
        tint.set_hsla(200 / 360, 0.5, 0.5, 1.0)
        run_filter(layer, "gimp:colorize", {"color": tint})
        tinted = color_hex(layer.get_pixel(5, 5))
        if tinted[0:2] == tinted[2:4] == tinted[4:6]:
            raise RuntimeError(f"colorize left it gray: {tinted}")
        run_filter(layer, "gimp:desaturate", {"mode": Gimp.DesaturateMode.LUMINANCE})
        run_filter(layer, "gimp:posterize", {"levels": 4})
        layer.levels_stretch()
        layer.equalize(False)
        run_filter(layer, "gimp:threshold", {"channel": value, "low": 0.5, "high": 1.0})
        final = color_hex(layer.get_pixel(5, 5))
        if final[:6] not in ("000000", "ffffff"):
            raise RuntimeError(f"threshold left {final}")
        if layer.get_filters():
            raise RuntimeError("merged filters are still on the layer")
    finally:
        image.delete()
    return f"11 color filters + 2 methods run; brightness 0.5 -> {brighter[:6]}, tint {tinted[:6]}"


def check_filters() -> str:
    """What apply_filter relies on: GEGL setting specs, enum names, merge in the selection."""
    blurbless = []
    kinds = set()
    for op in ("ripple", "gaussian-blur", "dropshadow", "noise-rgb", "cartoon", "vignette"):
        if not Gegl.has_operation(f"gegl:{op}"):
            raise RuntimeError(f"gegl:{op} is missing")
        for spec in Gegl.Operation.list_properties(f"gegl:{op}"):
            kinds.add(spec.value_type.name)
            if spec.get_blurb() is None:
                blurbless.append(f"{op}.{spec.name}")
    ripple = {s.name: s for s in Gegl.Operation.list_properties("gegl:ripple")}
    wave = ripple["wave-type"]
    choices = [v.value_nick for v in wave.enum_class]
    if "sine" not in choices:
        raise RuntimeError(f"wave-type choices {choices}")

    image, layer = gray_layer("#ffffff")
    try:
        image.select_rectangle(Gimp.ChannelOps.REPLACE, 0, 0, 10, 20)
        ripple_filter = Gimp.DrawableFilter.new(layer, "gegl:ripple", "verify")
        ripple_filter.get_config().set_property("wave-type", "triangle")  # by name
        layer.merge_filter(ripple_filter)
        invert = Gimp.DrawableFilter.new(layer, "gegl:invert-gamma", "verify")
        layer.merge_filter(invert)
        inside, outside = color_hex(layer.get_pixel(2, 5)), color_hex(layer.get_pixel(17, 5))
        if inside[:6] != "000000" or outside[:6] != "ffffff":
            raise RuntimeError(f"merge_filter ignored the selection: {inside} / {outside}")
        if layer.get_filters():
            raise RuntimeError("merged filters are still on the layer")
    finally:
        image.delete()
    return (
        f"types {sorted(kinds)}; ripple wave-type {choices}; enum set by name; "
        f"merge only inside the selection, baked in; no blurb: {blurbless or 'none'}"
    )


EDGE_SIZE = 64  # px; small, because seam_ratio reads every pixel in Python
SEAMLESS = (0.5, 2.0)  # seam ratios that tile without a visible line
SEAM = 3.0  # above this the wrap edge clearly stands out


def layer_bytes(layer: Gimp.Layer, x: int, y: int, width: int, height: int) -> bytes:
    """An area of a layer as R'G'B'A u8 bytes, read in one call (layer coordinates)."""
    area = Gegl.Rectangle.new(x, y, width, height)
    return layer.get_buffer().get(area, 1.0, "R'G'B'A u8", Gegl.AbyssPolicy.NONE)


def seam_ratio(layer: Gimp.Layer) -> float:
    """How much the wrap edge stands out: about 1 tiles cleanly, much more = a seam.

    Compares the jump from the last column to the first (and the last row to the
    first) with the average jump between neighbouring columns (rows) inside.
    """
    w, h = layer.get_width(), layer.get_height()
    data = layer_bytes(layer, 0, 0, w, h)

    def jump(a: tuple[int, int], b: tuple[int, int]) -> int:
        i, j = (a[1] * w + a[0]) * 4, (b[1] * w + b[0]) * 4
        return sum(abs(data[i + c] - data[j + c]) for c in range(3))  # red, green, blue

    wrap_x = statistics.mean(jump((w - 1, y), (0, y)) for y in range(h))
    inner_x = statistics.mean(jump((x, y), (x + 1, y)) for y in range(h) for x in range(w - 1))
    wrap_y = statistics.mean(jump((x, h - 1), (x, 0)) for x in range(w))
    inner_y = statistics.mean(jump((x, y), (x, y + 1)) for x in range(w) for y in range(h - 1))
    return round(max(wrap_x / max(inner_x, 1e-9), wrap_y / max(inner_y, 1e-9)), 2)


def wrapped_filter(layer: Gimp.Layer, operation: str, settings: dict[str, object]) -> None:
    """Run a filter as if the layer repeated, so its edges wrap (the bridge's wrapped_filter).

    The 3x3 tile trick: layer -> gegl:tile (repeats it) -> crop to 3 x 3 copies ->
    the filter -> crop the middle copy -> the layer's shadow buffer -> merge_shadow,
    which keeps the selection and makes an undo step, like GIMP's own filters.
    The 3 x 3 crop matters: on an endless input, blur and others change nothing.
    """
    w, h = layer.get_width(), layer.get_height()
    graph = Gegl.Node()
    source = graph.create_child("gegl:buffer-source")
    source.set_property("buffer", layer.get_buffer())
    repeat = graph.create_child("gegl:tile")
    sheet = graph.create_child("gegl:crop")
    for key, number in (("x", -w), ("y", -h), ("width", 3 * w), ("height", 3 * h)):
        sheet.set_property(key, float(number))
    work = graph.create_child(operation)
    for key, value in settings.items():
        work.set_property(key, value)
    middle = graph.create_child("gegl:crop")
    for key, number in (("x", 0), ("y", 0), ("width", w), ("height", h)):
        middle.set_property(key, float(number))
    shadow = layer.get_shadow_buffer()
    sink = graph.create_child("gegl:write-buffer")
    sink.set_property("buffer", shadow)
    source.link(repeat)
    repeat.link(sheet)
    sheet.link(work)
    work.link(middle)
    middle.link(sink)
    sink.process()
    shadow.flush()
    layer.merge_shadow(True)  # True = undoable
    layer.update(0, 0, w, h)


def noise_layer() -> tuple[Gimp.Image, Gimp.Layer]:
    """An EDGE_SIZE image of per-pixel noise on gray, which tiles cleanly by nature."""
    image, layer = gray_layer("#808080", EDGE_SIZE)
    run_filter(layer, "gegl:noise-rgb", {"red": 0.4, "green": 0.4, "blue": 0.4})
    return image, layer


def middle_after(change: Callable[[Gimp.Layer], object]) -> bytes:
    """The middle quarter of a fresh noise layer after `change` (far from the edges)."""
    image, layer = noise_layer()
    try:
        change(layer)
        quarter = EDGE_SIZE // 4
        return layer_bytes(layer, quarter, quarter, 2 * quarter, 2 * quarter)
    finally:
        image.delete()


def most_different(a: bytes, b: bytes) -> int:
    """The biggest difference between two equally long byte strings (0-255)."""
    return max(abs(x - y) for x, y in zip(a, b, strict=True))


def ratio_after(change: Callable[[Gimp.Layer], object], start: str = "noise") -> float:
    """seam_ratio of a fresh EDGE_SIZE layer after `change`.

    start "noise": noise_layer(); "empty": a transparent layer, for generators
    that replace everything.
    """
    if start == "noise":
        image, layer = noise_layer()
    else:
        image, layer = new_rgba_image(EDGE_SIZE, EDGE_SIZE)
    try:
        change(layer)
        return seam_ratio(layer)
    finally:
        image.delete()


def expect(found: dict[str, float], name: str, ratio: float, low: float, high: float) -> None:
    """Record a seam ratio and fail unless it lies between low and high."""
    found[name] = ratio
    if not low <= ratio <= high:
        raise RuntimeError(f"{name}: seam ratio {ratio}, expected {low}..{high}; so far {found}")


def expect_wrapped(found: dict[str, float], operation: str, settings: dict[str, object]) -> None:
    """Check the tile trick really ran the filter, wrapped around the edges.

    Three things: no seam, the pixels changed, and away from the edges they equal
    the normal filter's. "No seam" alone isn't enough: step 43's endless version changed nothing for blur
    and passed, because untouched noise has no seam either.
    """
    name = f"{operation.removeprefix('gegl:')}+tile trick"
    expect(found, name, ratio_after(lambda la: wrapped_filter(la, operation, settings)), *SEAMLESS)
    untouched = middle_after(lambda layer: None)
    wrapped = middle_after(lambda la: wrapped_filter(la, operation, settings))
    normal = middle_after(lambda la: run_filter(la, operation, settings))
    if wrapped == untouched:
        raise RuntimeError(f"{name} changed nothing")
    if most_different(wrapped, normal) > 1:
        raise RuntimeError(f"{name}: the middle differs from the normal filter")


def check_edges() -> str:
    """Filters on tileable textures: which ones wrap at the edges, and what makes them.

    A texture repeats, so its right edge meets its left edge. A filter that reads
    neighbouring pixels (blur) must wrap around there ("loop" abyss), or a seam
    appears. Measured with seam_ratio on per-pixel noise.
    """
    blur: dict[str, object] = {"std-dev-x": 3.0, "std-dev-y": 3.0}
    size: dict[str, object] = {"width": EDGE_SIZE, "height": EDGE_SIZE}
    specs = {s.name: s for s in Gegl.Operation.list_properties("gegl:gaussian-blur")}
    blur_edges = [v.value_nick for v in specs["abyss-policy"].enum_class]
    if "loop" in blur_edges:
        raise RuntimeError("gaussian-blur can loop now: the tile trick may not be needed")

    low, high = SEAMLESS
    found: dict[str, float] = {}
    expect(found, "noise", ratio_after(lambda layer: None), low, high)
    expect(
        found, "blur", ratio_after(lambda la: run_filter(la, "gegl:gaussian-blur", blur)), SEAM, 1e9
    )
    expect_wrapped(found, "gegl:gaussian-blur", blur)
    expect_wrapped(found, "gegl:oilify", {})
    # A centered filter works around the middle of what it gets: on the 3 x 3 sheet
    # that's a different, bigger effect, so apply_filter refuses wrap_edges for them.
    swirled = middle_after(lambda la: wrapped_filter(la, "gegl:whirl-pinch", {}))
    if (
        most_different(swirled, middle_after(lambda la: run_filter(la, "gegl:whirl-pinch", {})))
        < 50
    ):
        raise RuntimeError(
            "whirl-pinch wrapped now matches the normal filter: revisit CENTERED_FILTERS"
        )
    expect(
        found,
        "ripple loop",
        ratio_after(lambda la: run_filter(la, "gegl:ripple", {"abyss-policy": "loop"})),
        low,
        high,
    )
    tileable: dict[str, object] = {"tileable": True, **size}
    expect(
        found,
        "solid noise tileable",
        ratio_after(lambda la: run_filter(la, "gegl:noise-solid", tileable), "empty"),
        low,
        high,
    )
    no_size: dict[str, object] = {
        "tileable": True
    }  # wraps at its default 1024 px, not at the layer edge
    expect(
        found,
        "solid noise tileable, no size",
        ratio_after(lambda la: run_filter(la, "gegl:noise-solid", no_size), "empty"),
        SEAM,
        1e9,
    )
    perlin = ratio_after(lambda la: run_filter(la, "gegl:perlin-noise", {}), "empty")
    expect(found, "perlin", perlin, SEAM, 1e9)

    def perlin_seamless(layer: Gimp.Layer) -> None:
        run_filter(layer, "gegl:perlin-noise", {})
        run_filter(layer, "gegl:tile-seamless", {})

    expect(found, "perlin+tile-seamless", ratio_after(perlin_seamless, "empty"), 0, perlin / 2)

    def blur_then_offset(layer: Gimp.Layer) -> None:
        run_filter(layer, "gegl:gaussian-blur", blur)
        half = EDGE_SIZE // 2
        layer.offset(True, Gimp.OffsetType.WRAP_AROUND, Gegl.Color.new("#000000"), half, half)

    expect(found, "blur, then offset by half", ratio_after(blur_then_offset), low, high)

    # The tile trick keeps the layer and changes only (but really) the selected area.
    image, layer = noise_layer()
    try:
        half = EDGE_SIZE // 2
        left_before = layer_bytes(layer, 0, 0, half, EDGE_SIZE)
        right_before = layer_bytes(layer, half, 0, half, EDGE_SIZE)
        layer_id = layer.get_id()
        image.select_rectangle(Gimp.ChannelOps.REPLACE, 0, 0, half, EDGE_SIZE)
        wrapped_filter(layer, "gegl:gaussian-blur", blur)
        if layer_bytes(layer, 0, 0, half, EDGE_SIZE) == left_before:
            raise RuntimeError("the tile trick didn't change the selected area")
        if layer_bytes(layer, half, 0, half, EDGE_SIZE) != right_before:
            raise RuntimeError("the tile trick changed pixels outside the selection")
        if image.get_layers()[0].get_id() != layer_id:
            raise RuntimeError("the tile trick replaced the layer")
        # Some GEGL operations are hidden from DrawableFilter (GIMP prints an error).
        try:
            Gimp.DrawableFilter.new(layer, "gegl:linear-gradient", "verify")
        except TypeError:
            hidden = "refused (TypeError)"
        else:
            raise RuntimeError("gegl:linear-gradient is no longer hidden from DrawableFilter")
    finally:
        image.delete()
    return (
        f"blur edges {blur_edges} (no loop); seam ratios {found}; tile trick changes "
        f"the pixels, matches the normal filter inside, keeps the layer and the selection; "
        f"whirl-pinch can't wrap; linear-gradient {hidden}"
    )


def check_make_seamless() -> str:
    """What make_seamless does: tile-seamless on the whole layer, the selection kept.

    GIMP's Tile Seamless only changes the selected part, which leaves a seam; so
    the bridge clears the selection, runs it, and puts the user's selection back.
    """
    image, layer = new_rgba_image(EDGE_SIZE, EDGE_SIZE)
    try:
        run_filter(layer, "gegl:perlin-noise", {})
        before = seam_ratio(layer)
        image.select_rectangle(Gimp.ChannelOps.REPLACE, 0, 0, 20, 30)  # the user's selection
        saved = Gimp.Selection.save(image)
        Gimp.Selection.none(image)
        run_filter(layer, "gegl:tile-seamless", {})
        image.select_item(Gimp.ChannelOps.REPLACE, saved)
        image.remove_channel(saved)
        after = seam_ratio(layer)
        if not after < before / 2:
            raise RuntimeError(f"seam ratio {before} -> {after}: not seamless")
        if selection_bounds(image) != (0, 0, 20, 30):
            raise RuntimeError(f"selection not restored: {selection_bounds(image)}")
        if image.get_channels():
            raise RuntimeError("the saved selection channel was left behind")
    finally:
        image.delete()
    return f"whole layer {before} -> {after}; selection restored, no channel left"


def gradient_map(layer: Gimp.Layer, dark: str, light: str) -> None:
    """GIMP's Colors > Map > Gradient Map through dark -> light (the bridge's map_to_colors)."""
    gradient = Gimp.Gradient.new("verify gradient map")
    Gimp.context_push()
    try:
        gradient.segment_set_left_color(0, Gegl.Color.new(dark))
        gradient.segment_set_right_color(0, Gegl.Color.new(light))
        Gimp.context_set_gradient(gradient)
        procedure = Gimp.get_pdb().lookup_procedure("plug-in-gradmap")
        config = procedure.create_config()
        config.set_property("run-mode", Gimp.RunMode.NONINTERACTIVE)
        config.set_property("image", layer.get_image())
        config.set_core_object_array("drawables", [layer])  # set_property can't take a list
        status = procedure.run(config).index(0)
        if status != Gimp.PDBStatusType.SUCCESS:
            raise RuntimeError(f"plug-in-gradmap returned {status.value_nick}")
    finally:
        Gimp.context_pop()
        gradient.delete()


def check_generators() -> str:
    """What generate_texture relies on: sizes, tiling per generator, the gradient map.

    - plasma and sinus render only their width x height (default 1024 x 768): set
      them to the layer size, or a bigger layer stays partly empty.
    - noise-solid tiles with tileable + width/height; cell-noise (like perlin,
      simplex, plasma) needs tile-seamless afterwards.
    - checkerboard repeats when twice its cell size divides the layer.
    - plug-in-gradmap recolors by brightness, only inside the selection.
    """
    big, layer = new_rgba_image(1100, 900)
    try:
        run_filter(layer, "gegl:plasma", {})
        corner = layer_bytes(layer, 1090, 890, 1, 1)
        if corner[3] != 0:
            raise RuntimeError("plasma filled past 1024x768 without width/height: recheck")
        run_filter(layer, "gegl:plasma", {"width": 1100, "height": 900})
        if layer_bytes(layer, 1090, 890, 1, 1)[3] != 255:
            raise RuntimeError("plasma with the layer size left the corner empty")
    finally:
        big.delete()

    image, layer = new_rgba_image(EDGE_SIZE, EDGE_SIZE)
    try:
        run_filter(
            layer, "gegl:noise-solid", {"tileable": True, "width": EDGE_SIZE, "height": EDGE_SIZE}
        )
        solid = seam_ratio(layer)
        run_filter(layer, "gegl:cell-noise", {})
        cells_raw = seam_ratio(layer)
        run_filter(layer, "gegl:tile-seamless", {})
        cells = seam_ratio(layer)
        if not (solid < SEAMLESS[1] and cells < SEAMLESS[1] < SEAM < cells_raw):
            raise RuntimeError(f"seams: noise-solid {solid}, cells {cells_raw} -> {cells}")

        run_filter(layer, "gegl:checkerboard", {"x": 16, "y": 16})
        row = layer_bytes(layer, 0, 0, EDGE_SIZE, 1)
        period = 32 * 4  # two cells, 4 bytes a pixel
        if row[:period] != row[period : 2 * period]:
            raise RuntimeError("checkerboard doesn't repeat every two cells")

        image.select_rectangle(Gimp.ChannelOps.REPLACE, 0, 0, EDGE_SIZE // 2, EDGE_SIZE)
        run_filter(layer, "gegl:noise-solid", {"width": EDGE_SIZE, "height": EDGE_SIZE})
        gradient_map(layer, "#3b2a1a", "#c89a5a")
        inside = layer_bytes(layer, 0, 0, 1, 1)
        outside = layer_bytes(layer, EDGE_SIZE - 1, 0, 1, 1)
        if inside[0] == inside[1] == inside[2] or not inside[0] > inside[2]:
            raise RuntimeError(f"gradient map didn't tint the selection: {inside.hex()}")
        if outside.hex() not in ("000000ff", "ffffffff"):  # the checkerboard, untouched
            raise RuntimeError(
                f"gradient map changed pixels outside the selection: {outside.hex()}"
            )
    finally:
        image.delete()
    return (
        f"plasma needs width/height; seams noise-solid {solid}, cells {cells_raw} -> {cells}; "
        "checkerboard period 2 cells; gradient map tints the selection only"
    )


def pattern_fill(layer: Gimp.Layer, name: str) -> tuple[int, int]:
    """Fill the layer with one of GIMP's patterns (the bridge's fill_with_pattern); its size."""
    pattern = Gimp.Pattern.get_by_name(name)
    Gimp.context_push()
    try:
        Gimp.context_set_pattern(pattern)
        layer.edit_fill(Gimp.FillType.PATTERN)
    finally:
        Gimp.context_pop()
    _, width, height, _ = pattern.get_info()
    return width, height


def check_pattern_fill() -> str:
    """What fill(pattern=...) relies on: names, sizes, where the pattern starts, seams.

    - Gimp.Pattern.get_by_name gives None for an unknown name; get_info has the size.
    - The pattern repeats from the layer's top-left corner, not the image's.
    - Bricks repeats cleanly by itself (on a canvas a multiple of 96); Pine doesn't.
    """
    if Gimp.Pattern.get_by_name("No such pattern") is not None:
        raise RuntimeError("an unknown pattern name gave a pattern")
    image, layer = new_rgba_image(96 * 4, 96 * 4)
    try:
        size = pattern_fill(layer, "Bricks")
        bricks = seam_ratio(layer)
        offset = Gimp.Layer.new(
            image, "offset", 64, 64, Gimp.ImageType.RGBA_IMAGE, 100.0, Gimp.LayerMode.NORMAL
        )
        image.insert_layer(offset, None, 0)
        offset.set_offsets(10, 7)
        pattern_fill(offset, "Bricks")
        if layer_bytes(offset, 0, 0, 8, 1) != layer_bytes(layer, 0, 0, 8, 1):
            raise RuntimeError("the pattern doesn't start at the layer's corner")
        pine_size = pattern_fill(layer, "Pine")
        Gimp.Layer.resize(layer, pine_size[0], pine_size[1], 0, 0)
        pine = seam_ratio(layer)
        if size != (96, 96) or not bricks < SEAMLESS[1] < SEAM < pine:
            raise RuntimeError(f"Bricks {size} seam {bricks}, Pine {pine_size} seam {pine}")
    finally:
        image.delete()
    return f"Bricks {size} seam {bricks}; Pine {pine_size} alone seam {pine}; starts at the layer corner"


def check_map_set() -> str:
    """What generate_map_set and export_image(layer_id) rely on.

    - gegl:normal-map's default is DirectX style (a bump's top edge dark green);
      flip-y gives OpenGL style (top edge light green), which Blender expects.
    - tileable keeps a seamless height seamless.
    - A hidden layer saves through a temporary one-layer image (as the preview).
    """
    image, layer = new_rgba_image(EDGE_SIZE, EDGE_SIZE)
    try:
        gradient = Gimp.Gradient.new("verify bump")
        Gimp.context_push()
        try:
            gradient.segment_set_left_color(0, Gegl.Color.new("#ffffff"))
            gradient.segment_set_right_color(0, Gegl.Color.new("#000000"))
            Gimp.context_set_gradient(gradient)
            middle = EDGE_SIZE // 2
            layer.edit_gradient_fill(
                Gimp.GradientType.RADIAL, 0.0, False, 1, 0.0, False, middle, middle, middle, 2
            )
        finally:
            Gimp.context_pop()
            gradient.delete()
        run_filter(layer, "gegl:normal-map", {"scale": 10.0, "flip-y": True, "tileable": True})
        top = layer_bytes(layer, middle, middle - 12, 1, 1)
        right = layer_bytes(layer, middle + 12, middle, 1, 1)
        if not (top[1] > 128 and right[0] > 128):
            raise RuntimeError(f"not OpenGL style: top {top.hex()}, right {right.hex()}")

        run_filter(layer, "gegl:noise-solid", {"tileable": True, "width": 64, "height": 64})
        run_filter(layer, "gegl:normal-map", {"scale": 10.0, "flip-y": True, "tileable": True})
        seams = seam_ratio(layer)
        if seams > SEAMLESS[1]:
            raise RuntimeError(f"normal map of seamless noise has a seam: {seams}")

        layer.set_visible(False)
        alone = Gimp.Image.new(EDGE_SIZE, EDGE_SIZE, Gimp.ImageBaseType.RGB)
        copy = Gimp.Layer.new_from_drawable(layer, alone)
        alone.insert_layer(copy, None, 0)
        copy.set_visible(True)
        OUT_DIR.mkdir(exist_ok=True)
        path = OUT_DIR / "verify_hidden_layer.png"
        saved = Gimp.file_save(
            Gimp.RunMode.NONINTERACTIVE, alone, Gio.File.new_for_path(str(path)), None
        )
        alone.delete()
        if not saved or path.stat().st_size < 100:
            raise RuntimeError("the hidden layer wasn't saved")
    finally:
        image.delete()
    return (
        f"flip-y = OpenGL (top {top.hex()[:6]}, right {right.hex()[:6]}); "
        f"seamless normal map seam {seams}; hidden layer saved"
    )


def color_hex(color: Gegl.Color) -> str:
    """A color as 'rrggbbaa' (sRGB, 0-255)."""
    return bytes(color.get_bytes(Babl.format("R'G'B'A u8")).get_data()).hex()


def image_pixel(layer: Gimp.Layer, x: int, y: int) -> str:
    """The layer's pixel at image point x, y as 'rrggbbaa'; '00000000' outside the layer."""
    _, left, top = layer.get_offsets()
    if not (0 <= x - left < layer.get_width() and 0 <= y - top < layer.get_height()):
        return "00000000"
    return color_hex(layer.get_pixel(x - left, y - top))


def soft_pixels(layer: Gimp.Layer, y: int, width: int) -> int:
    """How many pixels along row y are partly see-through (an edge's blur)."""
    return sum(0x08 < int(image_pixel(layer, x, y)[6:], 16) < 0xF8 for x in range(width))


def box_path(image: Gimp.Image, shape: str, box: tuple[float, float, float, float]) -> Gimp.Path:
    """A closed path around x, y, w, h: a rectangle, or the ellipse inside it."""
    x, y, w, h = box
    path = Gimp.Path.new(image, shape)
    image.insert_path(path, None, 0)
    if shape == "ellipse":
        path.bezier_stroke_new_ellipse(x + w / 2, y + h / 2, w / 2, h / 2, 0.0)
    else:
        corners = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
        flat = [value for corner in corners for _ in range(3) for value in corner]
        path.stroke_new_from_points(Gimp.PathStrokeType.BEZIER, flat, True)
    return path


def check_vector_shapes() -> str:
    """What draw_shape(vector=true) relies on (GIMP 3.2 vector layers).

    - Gimp.VectorLayer.new(image, path) + fill/stroke setters; nothing is redrawn
      until refresh() (trap).
    - A see-through color comes out solid (alpha ignored, like paint).
    - Outline inside a box: the path moved in by half the width keeps the shape
      within x, y, w, h.
    - Scaling the image redraws the shape sharp; pixels get blurry.
    - Painting (edit_fill, edit_stroke_item) turns it into pixels; restore() undoes that.
    """
    image, _ = new_rgba_image(200, 200)
    try:
        width = 10
        half = width / 2
        path = box_path(image, "rectangle", (40 + half, 40 + half, 100 - width, 60 - width))
        layer = Gimp.VectorLayer.new(image, path)
        image.insert_layer(layer, None, 0)
        layer.set_enable_fill(True)
        layer.set_fill_color(Gegl.Color.new("#ff000080"))
        layer.set_enable_stroke(True)
        layer.set_stroke_color(Gegl.Color.new("#0000ff"))
        layer.set_stroke_width(float(width))
        # Without refresh(): colors redraw, but does a wider outline grow the layer?
        unrefreshed = image_pixel(layer, 90, 70), image_pixel(layer, 40, 70), layer.get_width()
        layer.refresh()
        inside, edge = image_pixel(layer, 90, 70), image_pixel(layer, 40, 70)
        refreshed_width = layer.get_width()
        outside = (
            image_pixel(layer, 38, 70),
            image_pixel(layer, 90, 38),
            image_pixel(layer, 141, 70),
        )
        if inside != "ff0000ff" or edge != "0000ffff" or any(p[6:] != "00" for p in outside):
            raise RuntimeError(f"inside {inside}, edge {edge}, outside {outside}")
        if path.get_name() != layer.get_name() or image.get_paths()[0].get_id() != path.get_id():
            raise RuntimeError("the layer isn't named after its path, or the path is gone")

        circle = Gimp.VectorLayer.new(image, box_path(image, "ellipse", (20, 20, 40, 40)))
        image.insert_layer(circle, None, 0)
        circle.set_enable_stroke(False)
        circle.set_fill_color(Gegl.Color.new("#00aa00"))
        circle.refresh()
        pixels = Gimp.Layer.new(
            image, "pixels", 200, 200, Gimp.ImageType.RGBA_IMAGE, 100.0, Gimp.LayerMode.NORMAL
        )
        image.insert_layer(pixels, None, 0)
        image.select_ellipse(Gimp.ChannelOps.REPLACE, 20, 20, 40, 40)
        pixels.edit_fill(Gimp.FillType.FOREGROUND)
        Gimp.Selection.none(image)
        image.scale(800, 800)
        row = 4 * 26  # where the circle's edge runs slanted
        sharp, blurry = soft_pixels(circle, row, 800), soft_pixels(pixels, row, 800)
        if circle.is_rasterized() or not sharp * 2 < blurry:
            raise RuntimeError(f"after scaling: soft pixels vector {sharp}, pixels {blurry}")

        image.select_rectangle(Gimp.ChannelOps.REPLACE, 150, 150, 20, 20)  # inside the circle
        circle.edit_fill(Gimp.FillType.FOREGROUND)
        Gimp.Selection.none(image)
        filled = circle.is_rasterized()
        circle.restore()
        stroke_path = box_path(image, "rectangle", (100, 100, 50, 50))
        circle.edit_stroke_item(stroke_path)
        stroked = circle.is_rasterized()
        if not (filled and stroked):
            raise RuntimeError(f"pixels after fill {filled}, after stroke {stroked}")
    finally:
        image.delete()
    return (
        f"before refresh() (inside, outline edge, width) {unrefreshed}, after "
        f"({inside}, {edge}, {refreshed_width}); #ff000080 -> solid; outline inside the box; "
        f"x4 scale soft pixels vector {sharp} vs pixels {blurry}; fill/stroke -> pixels"
    )


def check_svg_export() -> str:
    """What export_image(.svg) relies on: GIMP 3.2's own SVG export.

    - Gimp.file_save with a .svg name: vector layers become <path> with their colors,
      text layers <text>, pixel layers embedded <image>.
    - A one-layer image with a vector layer gives just the path.
    - No stray images are left behind.
    """
    image, layer = new_rgba_image(100, 100)
    try:
        layer.fill(Gimp.FillType.WHITE)
        vector = Gimp.VectorLayer.new(image, box_path(image, "ellipse", (10, 10, 60, 60)))
        image.insert_layer(vector, None, 0)
        vector.set_fill_color(Gegl.Color.new("#ff6600"))
        vector.set_stroke_color(Gegl.Color.new("#222222"))
        vector.refresh()
        font = Gimp.Font.get_by_name("Sans-serif")
        text = Gimp.TextLayer.new(image, "Hi", font, 20.0, Gimp.Unit.pixel())
        image.insert_layer(text, None, 0)
        OUT_DIR.mkdir(exist_ok=True)
        open_before = len(Gimp.get_images())
        path = OUT_DIR / "verify_logo.svg"
        if not Gimp.file_save(
            Gimp.RunMode.NONINTERACTIVE, image, Gio.File.new_for_path(str(path)), None
        ):
            raise RuntimeError("file_save .svg returned False")
        svg = path.read_text(encoding="utf-8").lower()
        found = {tag: svg.count(tag) for tag in ("<path", "<text", "<image")}
        if found != {"<path": 1, "<text": 1, "<image": 1} or 'fill="#ff6600"' not in svg:
            raise RuntimeError(f"svg holds {found}; orange fill {'#ff6600' in svg}")

        alone = Gimp.Image.new(100, 100, Gimp.ImageBaseType.RGB)
        alone.insert_layer(Gimp.Layer.new_from_drawable(vector, alone), None, 0)
        one = OUT_DIR / "verify_one_vector.svg"
        Gimp.file_save(Gimp.RunMode.NONINTERACTIVE, alone, Gio.File.new_for_path(str(one)), None)
        alone.delete()
        single = one.read_text(encoding="utf-8").lower()
        if single.count("<path") != 1 or "<image" in single:
            raise RuntimeError("the one-layer svg isn't just the path")
        stray = len(Gimp.get_images()) - open_before
        if stray:
            raise RuntimeError(f"{stray} stray image(s) left open by the svg export")
    finally:
        image.delete()
    return f"svg tags {found}, colors kept; one vector layer = one path; no stray images"


def ico_entry_count(path: Path) -> int:
    """How many icons an .ico file holds (its header: reserved, type 1, count)."""
    reserved, kind, count = struct.unpack("<HHH", path.read_bytes()[:6])
    if reserved != 0 or kind != 1:
        raise RuntimeError(f"{path.name} is not an icon file")
    return count


def check_variants() -> str:
    """What export_variants relies on.

    - image.scale on a duplicate keeps the original; vector outlines keep their width
      (trap), so the copy's widths are scaled by hand and refresh()ed.
    - A square icon: resize the image with offsets, merge visible, add alpha.
    - One layer per size in one image saves as one .ico holding every size; with alpha
      no stray "ICO" palette appears.
    """
    image, background = new_rgba_image(200, 100)
    copy = icon = None
    try:
        background.fill(Gimp.FillType.WHITE)
        logo = Gimp.VectorLayer.new(image, box_path(image, "rectangle", (25, 25, 150, 50)))
        image.insert_layer(logo, None, 0)
        logo.set_fill_color(Gegl.Color.new("#ff6600"))
        logo.set_stroke_color(Gegl.Color.new("#222222"))
        logo.set_stroke_width(12.0)
        logo.refresh()

        copy = image.duplicate()
        copy.scale(50, 25)
        scaled = copy.get_layers()[0]
        kept = scaled.get_stroke_width()
        scaled.set_stroke_width(kept * 0.25)
        scaled.refresh()
        if kept != 12.0 or scaled.get_stroke_width() != 3.0 or logo.get_stroke_width() != 12.0:
            raise RuntimeError(f"outline after scale {kept}, then {scaled.get_stroke_width()}")
        if (image.get_width(), copy.get_width(), copy.get_height()) != (200, 50, 25):
            raise RuntimeError("the duplicate's scale changed the original or the shape")

        background.set_visible(False)  # transparent=true leaves out the bottom layer
        icon = Gimp.Image.new(48, 48, Gimp.ImageBaseType.RGB)
        for size in (16, 32, 48):
            square = image.duplicate()
            try:
                square.scale(size, size // 2)
                outline = square.get_layers()[0]  # the logo: outline scaled like the bridge does
                outline.set_stroke_width(outline.get_stroke_width() * size / 200)
                outline.refresh()
                Gimp.Image.resize(square, size, size, 0, (size - square.get_height()) // 2)
                merged = square.merge_visible_layers(Gimp.MergeType.CLIP_TO_IMAGE)
                if not merged.has_alpha():
                    merged.add_alpha()
                merged.resize_to_image_size()
                layer = Gimp.Layer.new_from_drawable(merged, icon)
                icon.insert_layer(layer, None, 0)
                layer.set_name(f"{size}px")
            finally:
                square.delete()
        top_row, middle = image_pixel(layer, 24, 2), image_pixel(layer, 24, 24)
        if top_row[6:] != "00" or middle != "ff6600ff":
            raise RuntimeError(f"48 px icon: top row {top_row}, middle {middle}")

        OUT_DIR.mkdir(exist_ok=True)
        path = OUT_DIR / "verify_favicon.ico"
        palettes_before = len(Gimp.palettes_get_list("ICO"))
        Gimp.file_save(Gimp.RunMode.NONINTERACTIVE, icon, Gio.File.new_for_path(str(path)), None)
        entries = ico_entry_count(path)
        stray = len(Gimp.palettes_get_list("ICO")) - palettes_before
        if entries != 3 or stray:
            raise RuntimeError(f"ico holds {entries} icons; {stray} stray ICO palette(s)")
    finally:
        for done in (image, copy, icon):
            if done is not None:
                done.delete()
    return (
        f"outline stays {kept} px after scale, set to 3.0 by hand; original untouched; "
        f"wide logo centered on a see-through square; .ico with {entries} sizes, no palette"
    )


def check_palette_snap() -> str:
    """What save_palette, get_palette and snap_to_palette rely on.

    - Gimp.Palette.new + add_entry; get_colors / get_entry_name read it back.
    - Most common exact colors find the real brand colors (edge blends are rare).
    - The nearest color by GIMP: a 1x1 image through Indexed with the custom palette.
    - Snap: copy -> Transfer-alpha mask -> Indexed (no dither) -> RGB -> apply mask ->
      shadow buffer of the same layer: exact colors, soft edges kept, selection obeyed.
    - A text layer is recolored with set_color and stays text.
    """
    palette = Gimp.Palette.new("verify brand")
    image, layer = new_rgba_image(100, 100)
    try:
        for name, hex_color in (("primary", "#ff6600"), ("ink", "#222222"), ("paper", "#ffffff")):
            palette.add_entry(name, Gegl.Color.new(hex_color))
        read_back = [
            (palette.get_entry_name(i)[1], color_hex(color)[:6])
            for i, color in enumerate(palette.get_colors())
        ]
        if read_back != [("primary", "ff6600"), ("ink", "222222"), ("paper", "ffffff")]:
            raise RuntimeError(f"palette reads back {read_back}")

        nearest = {}
        for hex_color in ("#f06010", "#303030", "#888888"):
            one = Gimp.Image.new(1, 1, Gimp.ImageBaseType.RGB)
            dot = Gimp.Layer.new(
                one, "c", 1, 1, Gimp.ImageType.RGB_IMAGE, 100.0, Gimp.LayerMode.NORMAL
            )
            one.insert_layer(dot, None, 0)
            dot.set_pixel(0, 0, Gegl.Color.new(hex_color))
            one.convert_indexed(
                Gimp.ConvertDitherType.NONE,
                Gimp.ConvertPaletteType.CUSTOM,
                0,
                False,
                False,
                palette.get_name(),
            )
            nearest[hex_color] = color_hex(dot.get_pixel(0, 0))[:6]
            one.delete()
        if nearest["#f06010"] != "ff6600" or nearest["#303030"] != "222222":
            raise RuntimeError(f"nearest colors {nearest}")

        # An off-brand orange circle with soft (antialiased) edges, on a transparent layer.
        Gimp.context_push()
        Gimp.context_set_antialias(True)
        image.select_ellipse(Gimp.ChannelOps.REPLACE, 10, 10, 80, 80)
        Gimp.context_set_foreground(Gegl.Color.new("#f06010"))
        layer.edit_fill(Gimp.FillType.FOREGROUND)
        Gimp.context_pop()
        Gimp.Selection.none(image)
        soft_before = soft_pixels(layer, 30, 100)

        counts: dict[str, int] = {}
        data = layer.get_buffer().get(
            Gegl.Rectangle.new(0, 0, 100, 100), 1.0, "R'G'B'A u8", Gegl.AbyssPolicy.NONE
        )
        for i in range(0, len(data), 4):
            if data[i + 3]:
                key = data[i : i + 3].hex()
                counts[key] = counts.get(key, 0) + 1
        top = max(counts, key=counts.__getitem__)
        if top != "f06010":
            raise RuntimeError(f"most common color {top}")

        image.select_rectangle(Gimp.ChannelOps.REPLACE, 0, 0, 50, 100)  # the left half only
        layer_id = layer.get_id()
        temporary = Gimp.Image.new(100, 100, Gimp.ImageBaseType.RGB)
        copy = Gimp.Layer.new_from_drawable(layer, temporary)
        temporary.insert_layer(copy, None, 0)
        copy.add_mask(copy.create_mask(Gimp.AddMaskType.ALPHA_TRANSFER))
        temporary.convert_indexed(
            Gimp.ConvertDitherType.NONE,
            Gimp.ConvertPaletteType.CUSTOM,
            0,
            False,
            True,
            palette.get_name(),
        )
        temporary.convert_rgb()
        copy.remove_mask(Gimp.MaskApplyMode.APPLY)
        graph = Gegl.Node()
        source = graph.create_child("gegl:buffer-source")
        source.set_property("buffer", copy.get_buffer())
        shadow = layer.get_shadow_buffer()
        sink = graph.create_child("gegl:write-buffer")
        sink.set_property("buffer", shadow)
        source.link(sink)
        sink.process()
        shadow.flush()
        layer.merge_shadow(True)
        layer.update(0, 0, 100, 100)
        temporary.delete()
        Gimp.Selection.none(image)
        left, right = image_pixel(layer, 30, 50), image_pixel(layer, 70, 50)
        soft_after = soft_pixels(layer, 30, 50)  # the left edge only: inside the selection
        if left != "ff6600ff" or right != "f06010ff" or layer.get_id() != layer_id:
            raise RuntimeError(f"after snap: left {left}, right {right}")
        if soft_after == 0:
            raise RuntimeError("snapping made the soft edge hard")

        font = Gimp.Font.get_by_name("Sans-serif")
        text = Gimp.TextLayer.new(image, "Hi", font, 20.0, Gimp.Unit.pixel())
        image.insert_layer(text, None, 0)
        text.set_color(Gegl.Color.new(f"#{nearest['#303030']}"))
        if not text.is_text_layer() or color_hex(text.get_color())[:6] != "222222":
            raise RuntimeError("the text layer wasn't recolored as text")
    finally:
        image.delete()
        palette.delete()
    return (
        f"palette read back by name; nearest by GIMP {nearest}; most common = f06010; "
        f"snap left half -> ff6600, right kept, soft edge pixels {soft_before} -> "
        f"{soft_after} (half row); same layer; text recolored as text"
    )


def checkpoint_test_image() -> Gimp.Image:
    """An RGB image with a text layer in a hidden group, a vector shape, a path and a selection."""
    image, background = new_rgba_image(100, 80)
    background.fill(Gimp.FillType.WHITE)
    group = Gimp.GroupLayer.new(image, "group")
    image.insert_layer(group, None, 0)
    text = Gimp.TextLayer.new(
        image, "Hi", Gimp.Font.get_by_name("Sans-serif"), 20, Gimp.Unit.pixel()
    )
    image.insert_layer(text, group, 0)
    text.set_opacity(55.0)
    group.set_visible(False)
    path = Gimp.Path.new(image, "triangle")
    stroke = path.bezier_stroke_new_moveto(10, 10)
    path.bezier_stroke_lineto(stroke, 60, 10)
    path.bezier_stroke_lineto(stroke, 60, 60)
    path.stroke_close(stroke)
    image.insert_path(path, None, 0)
    image.insert_layer(Gimp.VectorLayer.new(image, path), None, 0)
    loose = Gimp.Path.new(image, "loose")  # a path no vector layer uses
    loose.bezier_stroke_lineto(loose.bezier_stroke_new_moveto(5, 5), 90, 70)
    image.insert_path(loose, None, 0)
    image.select_ellipse(Gimp.ChannelOps.REPLACE, 20, 10, 40, 30)  # soft (antialiased) edges
    Gimp.context_push()
    Gimp.context_set_foreground(Gegl.Color.new("#ff6600"))
    background.edit_fill(Gimp.FillType.FOREGROUND)  # soft-edged pixels to compare
    Gimp.context_pop()
    image.set_selected_layers([background])
    return image


def layer_tree(layers: list[Gimp.Layer]) -> list[tuple[object, ...]]:
    """Kind, name, visibility, opacity and children of each layer, top first."""
    return [
        (
            type(layer).__name__,
            layer.get_name(),
            layer.get_visible(),
            round(layer.get_opacity()),
            layer_tree(layer.get_children()) if layer.is_group() else [],
        )
        for layer in layers
    ]


def selection_mask(image: Gimp.Image) -> bytes:
    """The selection's pixels (0-255), soft edges included."""
    rect = Gegl.Rectangle.new(0, 0, image.get_width(), image.get_height())
    return bytes(image.get_selection().get_buffer().get(rect, 1.0, "Y u8", Gegl.AbyssPolicy.NONE))


def check_checkpoints() -> str:
    """What checkpoint/restore rely on: save a copy, then copy everything back in place."""
    image = checkpoint_test_image()
    OUT_DIR.mkdir(exist_ok=True)
    direct, snapshot_file = OUT_DIR / "verify_direct.xcf", OUT_DIR / "verify_checkpoint.xcf"
    try:
        # The trap: saving the image itself marks it saved and renames it.
        trap = image.duplicate()
        trap.get_layers()[-1].fill(Gimp.FillType.WHITE)  # an unsaved change
        if not trap.is_dirty():
            raise RuntimeError("the test copy should have unsaved changes")
        Gimp.file_save(Gimp.RunMode.NONINTERACTIVE, trap, Gio.File.new_for_path(str(direct)), None)
        if trap.is_dirty() or trap.get_file() is None:
            raise RuntimeError("saving an image as XCF no longer marks it saved (trap gone?)")
        trap.delete()

        # The way around it: save a duplicate, which is the newest image until deleted.
        was_dirty = image.is_dirty()
        copy = image.duplicate()
        if Gimp.get_images()[0].get_id() != copy.get_id():
            raise RuntimeError("a duplicate isn't the newest open image")
        copy_vector_path = copy.get_layers()[0].get_path()
        if copy_vector_path.get_name() != "triangle copy":
            raise RuntimeError(f"duplicate named the vector path {copy_vector_path.get_name()!r}")
        copy_vector_path.set_name("triangle")  # as save_snapshot does
        Gimp.file_save(
            Gimp.RunMode.NONINTERACTIVE, copy, Gio.File.new_for_path(str(snapshot_file)), None
        )
        copy.delete()
        if image.get_file() is not None or image.is_dirty() != was_dirty:
            raise RuntimeError("saving a duplicate changed the original's file or unsaved mark")
        before_tree, before_mask = layer_tree(image.get_layers()), selection_mask(image)
        before_pixels = layer_bytes(image.get_layers()[-1], 0, 0, 100, 80)

        # Changes after the checkpoint: other mode, size, layers, no selection, no paths.
        image.convert_grayscale()
        image.resize(150, 150, 0, 0)
        image.insert_layer(
            Gimp.Layer.new(
                image, "after", 150, 150, Gimp.ImageType.GRAYA_IMAGE, 100.0, Gimp.LayerMode.NORMAL
            ),
            None,
            0,
        )
        Gimp.Selection.none(image)

        # Restore in place, as the bridge's restore_from does.
        snapshot = Gimp.file_load(
            Gimp.RunMode.NONINTERACTIVE, Gio.File.new_for_path(str(snapshot_file))
        )
        image_id = image.get_id()
        try:
            if selection_mask(snapshot) == before_mask:
                raise RuntimeError(
                    "an XCF no longer reloads the selection relabelled Y' u8: GIMP fixed it?"
                    " The raw copy still works; update GIMP_API.md"
                )
            image.undo_group_start()
            for layer in image.get_layers():
                image.remove_layer(layer)
            for path in image.get_paths():
                image.remove_path(path)
            image.convert_rgb()
            if image.get_precision() != snapshot.get_precision():
                image.convert_precision(snapshot.get_precision())
            image.resize(snapshot.get_width(), snapshot.get_height(), 0, 0)
            names = []
            for position, layer in enumerate(snapshot.get_layers()):
                copy = Gimp.Layer.new_from_drawable(layer, image)
                image.insert_layer(copy, None, position)
                names.append(copy.get_name())
                copy.set_name(layer.get_name())
            # The vector layer's copy brought its path; import only the loose one.
            brought = [path.get_name() for path in image.get_paths()]
            if brought != ["triangle copy"]:
                raise RuntimeError(f"copying the vector layer brought paths {brought}")
            image.get_paths()[0].set_name("triangle")  # as restore_from does
            svg = snapshot.export_path_to_string(snapshot.get_path_by_name("loose"))
            image.import_paths_from_string(svg, len(svg.encode()), False, False)
            # The selection's bytes as they are, each side keeping its format name.
            rect = Gegl.Rectangle.new(0, 0, 100, 80)
            source, target = snapshot.get_selection(), image.get_selection()
            data = source.get_buffer().get(
                rect, 1.0, Babl.get_name(source.get_format()), Gegl.AbyssPolicy.NONE
            )
            shadow = target.get_shadow_buffer()
            shadow.set(rect, Babl.get_name(target.get_format()), data)
            shadow.flush()
            target.merge_shadow(True)
            image.undo_group_end()
            path_names = [path.get_name() for path in image.get_paths()]
        finally:
            snapshot.delete()

        if any(not name.endswith(" copy") for name in names):
            raise RuntimeError(f"copied layers no longer get ' copy' names: {names}")
        if image.get_id() != image_id or image.get_base_type() != Gimp.ImageBaseType.RGB:
            raise RuntimeError("restore changed the image id or left it gray")
        if (image.get_width(), image.get_height()) != (100, 80):
            raise RuntimeError(f"size after restore {image.get_width()}x{image.get_height()}")
        if layer_tree(image.get_layers()) != before_tree:
            raise RuntimeError(f"layers {layer_tree(image.get_layers())} != {before_tree}")
        if selection_mask(image) != before_mask:
            raise RuntimeError("the selection didn't come back pixel for pixel")
        if layer_bytes(image.get_layers()[-1], 0, 0, 100, 80) != before_pixels:
            raise RuntimeError("the soft-edged background pixels changed")
        if sorted(path_names) != ["loose", "triangle"]:
            raise RuntimeError(f"paths after restore: {path_names}")
        if len(Gimp.get_images()) != 2:  # the main test image and this one
            raise RuntimeError(f"{len(Gimp.get_images())} images open: a copy was left behind")
    finally:
        image.delete()
        direct.unlink(missing_ok=True)
        snapshot_file.unlink(missing_ok=True)
    return (
        "direct XCF save marks the image saved (trap); a saved duplicate doesn't; restore in "
        "place keeps the id, size, mode, text/vector/group layers, pixels, path names; "
        "duplicate renames vector paths, the soft selection needs a byte copy (Y' u8 label)"
    )


def check_procedure_search() -> str:
    """What search_procedures relies on: the PDB list, enum types, text choices, menus."""
    pdb = Gimp.get_pdb()
    names = set(pdb.query_procedures(*[".*"] * 8))  # 8 fields, all matching
    if len(names) < 900:
        raise RuntimeError(f"only {len(names)} procedures")
    # The procedures the bridge hides must still exist under these names
    for risky in ("python-fu-eval", "plug-in-script-fu-eval", "plug-in-script-fu-server"):
        if risky not in names:
            raise RuntimeError(f"{risky} is gone: check HIDDEN_PROCEDURES for a new name")
    # Every enum argument's type is in GIMP's or GEGL's type library (enum_type uses
    # those: building hundreds of enums from spec.enum_class crashed the plug-in)
    enums = set()
    for name in names:
        procedure = pdb.lookup_procedure(name)
        for spec in [*procedure.get_arguments(), *procedure.get_return_values()]:
            if spec.value_type.is_a(GObject.TYPE_ENUM):
                enums.add(spec.value_type.name)
    missing = [
        type_name
        for type_name in sorted(enums)
        if getattr(Gimp, type_name.removeprefix("Gimp"), None) is None
        and getattr(Gegl, type_name.removeprefix("Gegl"), None) is None
    ]
    if missing:
        raise RuntimeError(f"enum types in no library: {missing}")
    # A text choice (Gimp.ParamChoice) lists its names; the default is a plain field
    png = pdb.lookup_procedure("file-png-export")
    spec = next(s for s in png.get_arguments() if s.name == "format")
    choices = list(Gimp.param_spec_choice_get_choice(spec).list_nicks())
    if not isinstance(spec, Gimp.ParamChoice) or "rgba8" not in choices:
        raise RuntimeError(f"PNG format: {type(spec).__name__} {choices}")
    if spec.default_value != "auto":
        raise RuntimeError(f"PNG format default {spec.default_value!r}")
    # Menu paths: a root, submenus and [sections]; the label is separate
    shadow = pdb.lookup_procedure("script-fu-drop-shadow")
    if shadow.get_menu_paths()[0] != "<Image>/Filters/Light and Shadow/[Shadow]":
        raise RuntimeError(f"drop shadow menu {shadow.get_menu_paths()}")
    return (
        f"{len(names)} procedures, {len(enums)} enum types all in a type library, "
        "PNG format choices + default, menu path with [section]"
    )


def check_call_procedure() -> str:
    """What call_procedure relies on: GIMP's silent cases and the array conversions."""
    pdb = Gimp.get_pdb()
    image = Gimp.Image.new(64, 64, Gimp.ImageBaseType.RGB)
    layer = Gimp.Layer.new(
        image, "bg", 64, 64, Gimp.ImageType.RGBA_IMAGE, 100, Gimp.LayerMode.NORMAL
    )
    image.insert_layer(layer, None, 0)
    target = OUT_DIR / "call_procedure_overwrite.png"
    try:
        # An out-of-range number is ignored with only a warning (trap: we check ranges)
        opacity = pdb.lookup_procedure("gimp-context-set-opacity").create_config()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # GLib's "out of range" warning
            opacity.set_property("opacity", 500.0)
        if opacity.get_property("opacity") == 500.0:
            raise RuntimeError("GIMP now takes 500 opacity: range check may be unneeded")
        # Run mode defaults to non-interactive (no dialogs)
        crop = pdb.lookup_procedure("plug-in-zealouscrop")
        if crop.get_arguments()[0].default_value != Gimp.RunMode.NONINTERACTIVE:
            raise RuntimeError("run-mode default is no longer non-interactive")
        # A number list goes in as the boxed array (a GObject.Value is refused)
        paint = pdb.lookup_procedure("gimp-paintbrush-default")
        config = paint.create_config()
        config.set_property("drawable", layer)
        holder = GObject.Value(Gimp.DoubleArray)
        Gimp.value_set_double_array(holder, [5.0, 5.0, 60.0, 60.0])
        config.set_property("strokes", holder.get_boxed())
        if paint.run(config).index(0) != Gimp.PDBStatusType.SUCCESS:
            raise RuntimeError("paintbrush with a boxed stroke list failed")
        if layer.get_pixel(30, 30).get_rgba()[3] == 0:
            raise RuntimeError("the stroke painted nothing")
        # Object lists come back through get_core_object_array, number lists via get_values
        layers = pdb.lookup_procedure("gimp-image-get-layers")
        config = layers.create_config()
        config.set_property("image", image)
        found = layers.run(config).get_core_object_array(1)
        if [item.get_id() for item in found] != [layer.get_id()]:
            raise RuntimeError(f"layer list {found}")
        dash = pdb.lookup_procedure("gimp-context-get-line-dash-pattern")
        dashes = dash.run(dash.create_config()).index(1)  # .get_values() raises TypeError
        values = Gimp.value_get_double_array(GObject.Value(Gimp.DoubleArray, dashes))
        # A file export replaces an existing file without asking (trap: we ask)
        target.write_bytes(b"old")
        export = pdb.lookup_procedure("file-png-export").create_config()
        export.set_property("image", image)
        export.set_property("file", Gio.File.new_for_path(str(target)))
        pdb.lookup_procedure("file-png-export").run(export)
        if target.read_bytes() == b"old":
            raise RuntimeError("PNG export no longer replaces files: overwrite check unneeded")
    finally:
        image.delete()
        target.unlink(missing_ok=True)
    return (
        "out-of-range number ignored (trap); run-mode defaults non-interactive; "
        f"boxed number list paints; layer list + number list ({list(values)}) read back; "
        "PNG export replaces files silently (trap)"
    )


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
    # Anything deprecated (GIMP's API or PyGObject's) fails its check: they warn
    # before a later version removes it. Add new finds to DEPRECATED_* in
    # tests/test_gimp_traps.py.
    warnings.simplefilter("error", DeprecationWarning)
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
        ("Draw shapes", check_draw_shapes),
        ("Curve path", check_curve_path),
        ("Files", check_files),
        ("Selections", check_selections),
        ("Transforms", check_transforms),
        ("Text", check_text),
        ("Fill", check_fill),
        ("Layers", check_layers),
        ("Gradient", check_gradient),
        ("Adjustments", check_adjustments),
        ("Filters", check_filters),
        ("Edges", check_edges),
        ("Make seamless", check_make_seamless),
        ("Generators", check_generators),
        ("Pattern fill", check_pattern_fill),
        ("Map set", check_map_set),
        ("Vector shapes", check_vector_shapes),
        ("SVG export", check_svg_export),
        ("Variants", check_variants),
        ("Palette snap", check_palette_snap),
        ("Checkpoints", check_checkpoints),
        ("Procedure search", check_procedure_search),
        ("Call procedure", check_call_procedure),
    ]
    results = [run_check(name, check) for name, check in checks]

    image.delete()
    print(f"\n{sum(results)}/{len(results)} checks passed")


if __name__ == "__main__":
    main()
