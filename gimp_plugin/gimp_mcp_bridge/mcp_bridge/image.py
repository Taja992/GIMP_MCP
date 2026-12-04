"""Whole images: create_canvas, open_image, export_image, export_variants, resize_canvas."""

from pathlib import Path

import gi

from mcp_bridge.common import (
    MAX_NAME_LENGTH,
    CommandError,
    JsonDict,
    find_image,
    find_layer,
    is_allowed_color,
    is_see_through,
    is_vector_shape,
    one_undo_step,
    open_window,
    read_flag,
    require_int,
    require_path,
    require_size,
    set_vector_style,
    top_layers,
    use_paint_color,
    user_context_kept,
)

# Pick which versions of GIMP's libraries to load *before* importing them.
gi.require_version("Gimp", "3.0")
gi.require_version("Gegl", "0.4")
gi.require_version("Babl", "0.1")
from gi.repository import Gimp, Gio  # noqa: E402  (after require_version)


def image_with_only(layer: Gimp.Layer) -> Gimp.Image:
    """A new temporary image, canvas-sized, holding a copy of `layer` at its position.

    The copy is shown as painted: visible, full opacity, normal mode, even if
    the original is hidden or faded. The original layer is not touched.
    """
    source = layer.get_image()
    alone = Gimp.Image.new(source.get_width(), source.get_height(), source.get_base_type())
    copy = Gimp.Layer.new_from_drawable(layer, alone)  # keeps the offsets; groups keep children
    alone.insert_layer(copy, None, 0)
    copy.set_visible(True)
    copy.set_opacity(100.0)
    copy.set_mode(Gimp.LayerMode.NORMAL)
    return alone


def handle_create_canvas(args: JsonDict) -> JsonDict:
    """Make a new image with one "Background" layer filled with a color, and show it.

    Setting up a new image isn't an undo step (like File > New), and the user's
    foreground color is left as it was.
    """
    width = require_size(args.get("width"), "width")
    height = require_size(args.get("height"), "height")
    background = args.get("background", "#ffffff")
    if not is_allowed_color(background):
        raise CommandError(
            "InvalidArgument",
            f"'background' must be a hex color or 'transparent', not {background!r}",
            'e.g. {"background": "#ffffff"} ("#rgb", "#rrggbb", "#rrggbbaa" or "transparent")',
        )

    transparent = background == "transparent"
    # A see-through color needs a layer with alpha to show it.
    see_through = transparent or is_see_through(background)
    image = Gimp.Image.new(width, height, Gimp.ImageBaseType.RGB)
    try:
        image.undo_disable()  # the setup below isn't something to undo
        layer = Gimp.Layer.new(
            image,
            "Background",
            width,
            height,
            Gimp.ImageType.RGBA_IMAGE if see_through else Gimp.ImageType.RGB_IMAGE,
            100.0,
            Gimp.LayerMode.NORMAL,
        )
        image.insert_layer(layer, None, 0)
        if transparent:
            layer.fill(Gimp.FillType.TRANSPARENT)
        else:
            with user_context_kept():
                use_paint_color(background)
                layer.edit_fill(Gimp.FillType.FOREGROUND)  # layer.fill ignores opacity
        image.undo_enable()
        image.clean_all()  # nothing to save yet, like a fresh File > New image
    except Exception:
        image.delete()  # don't leave a half-made image behind
        raise

    window = open_window(image)  # a window, so the user can watch the work
    Gimp.displays_flush()
    return {
        "image_id": image.get_id(),
        "layer_id": layer.get_id(),
        "width": width,
        "height": height,
        "window": window,
    }


# .svg = GIMP 3.2's own SVG export: vector layers become paths, text stays text,
# pixel layers are embedded as PNG pictures (verified).
EXPORT_TYPES = (".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp", ".xcf", ".svg")


def handle_open_image(args: JsonDict) -> JsonDict:
    """Open an image file in GIMP, in a new window."""
    path = require_path(args.get("path"), "path")
    if not path.is_file():  # file_load doesn't raise for a missing file (verified)
        raise CommandError(
            "InvalidArgument",
            f"no file at {path}",
            "Check the path; it must be a full path to an existing image file.",
        )
    image = Gimp.file_load(Gimp.RunMode.NONINTERACTIVE, Gio.File.new_for_path(str(path)))
    if image is None or not image.is_valid():
        raise CommandError("OpenFailed", f"GIMP could not open {path}", "Is it an image file?")
    window = open_window(image)
    Gimp.displays_flush()
    return {
        "image_id": image.get_id(),
        "name": image.get_name(),
        "width": image.get_width(),
        "height": image.get_height(),
        "layers": top_layers(image),  # top first: the ids to edit, so nothing is guessed
        "window": window,
    }


def handle_export_image(args: JsonDict) -> JsonDict:
    """Save an image to a file; the format follows the extension (visible layers merged).

    layer_id saves only that layer, canvas-sized and as painted (even if hidden), through
    the same temporary one-layer image as a one-layer preview (e.g. one texture map).
    """
    path = require_path(args.get("path"), "path")
    if path.suffix.lower() not in EXPORT_TYPES:
        raise CommandError(
            "InvalidArgument",
            f"can't export to {path.suffix or 'a file without an extension'}",
            f"Use one of: {', '.join(EXPORT_TYPES)}.",
        )
    if not path.parent.is_dir():
        raise CommandError(
            "InvalidArgument", f"the folder {path.parent} doesn't exist", "Use an existing folder."
        )
    if path.exists() and not read_flag(args, "overwrite"):
        raise CommandError(
            "FileExists",
            f"{path} already exists",
            "Pick another name, or pass overwrite=true if replacing it is really wanted.",
        )
    layer_id = args.get("layer_id")
    if layer_id is not None and args.get("image_id") is not None:
        raise CommandError(
            "InvalidArgument",
            "give 'image_id' or 'layer_id', not both",
            "layer_id alone saves that layer; image_id alone saves the whole image.",
        )
    layer = find_layer(layer_id) if layer_id is not None else None
    image = layer.get_image() if layer is not None else find_image(args)
    saved = image_with_only(layer) if layer is not None else image
    try:
        size = save_file(saved, path)
    finally:
        if saved is not image:
            saved.delete()  # the temporary one-layer image
    result: JsonDict = {
        "image_id": image.get_id(),
        "path": str(path),
        "bytes": size,
        "width": image.get_width(),
        "height": image.get_height(),
    }
    if layer is not None:
        result["layer_id"] = layer.get_id()
    return result


DEFAULT_VARIANT_SIZES = (16, 32, 48, 64, 128, 256, 512)  # px, longest side (server: same)
FAVICON_SIZES = (16, 32, 48)  # px, the usual favicon.ico sizes, one layer each
MAX_VARIANTS = 20
FILE_NAME_FORBIDDEN = set('<>:"/\\|?*')  # not allowed in Windows file names


def read_variant_sizes(args: JsonDict) -> list[int]:
    """args["sizes"] (default: the common logo set), each 1 to MAX_CANVAS_SIZE, sorted."""
    sizes = args.get("sizes", list(DEFAULT_VARIANT_SIZES))
    if not isinstance(sizes, list) or not 1 <= len(sizes) <= MAX_VARIANTS:
        raise CommandError(
            "InvalidArgument",
            f"'sizes' must be a list of 1 to {MAX_VARIANTS} sizes in pixels",
            'e.g. {"sizes": [16, 32, 64, 512]}; leave it out for the common logo set',
        )
    return sorted({require_size(size, "sizes") for size in sizes})


def read_file_name(args: JsonDict) -> str:
    """args["name"]: the start of every file name (e.g. "logo" -> logo-32.png)."""
    name = args.get("name")
    if (
        not isinstance(name, str)
        or not 0 < len(name) <= MAX_NAME_LENGTH
        or FILE_NAME_FORBIDDEN & set(name)
    ):
        raise CommandError(
            "InvalidArgument",
            f"'name' must be a plain file name start like 'logo', not {name!r}",
            "No folders or <>:\"/\\|?* in it; the folder goes in 'folder'.",
        )
    return name


def scale_vector_outlines(layers: list[Gimp.Layer], factor: float) -> None:
    """Scale every vector shape's outline width by `factor` (into groups too).

    GIMP's Scale Image scales the shapes but keeps the outline width (verified), so a
    variant would look different from the logo without this.
    """
    for layer in layers:
        if layer.is_group():
            scale_vector_outlines(layer.get_children(), factor)
        elif is_vector_shape(layer) and layer.get_enable_stroke():
            set_vector_style(layer, width=layer.get_stroke_width() * factor)


def scaled_copy(source: Gimp.Image, longest: int) -> Gimp.Image:
    """A duplicate of `source` scaled so its longest side is `longest`, shape kept.

    Uses the interpolation from GIMP's Preferences, as Image > Scale Image does.
    The caller deletes the copy.
    """
    copy = source.duplicate()
    width, height = source.get_width(), source.get_height()
    factor = longest / max(width, height)
    copy.scale(max(1, round(width * factor)), max(1, round(height * factor)))
    scale_vector_outlines(copy.get_layers(), factor)
    return copy


def add_square_icon(icon: Gimp.Image, source: Gimp.Image, size: int) -> None:
    """Add `source`, scaled to fit `size` x `size` and centered, as one layer of `icon`.

    An icon is square; a wide logo gets transparent space above and below.
    """
    image = scaled_copy(source, size)  # a whole image, so resize takes offsets
    try:
        left, top = (size - image.get_width()) // 2, (size - image.get_height()) // 2
        image.resize(size, size, left, top)
        merged = image.merge_visible_layers(Gimp.MergeType.CLIP_TO_IMAGE)
        if merged is None:  # hidden layers stay in the copy; only the merged one is used
            raise CommandError("NothingVisible", "no visible layers to export", "Show a layer.")
        if not merged.has_alpha():
            merged.add_alpha()  # without alpha the new space is a color, and the ICO gets a palette
        merged.resize_to_image_size()
        layer = Gimp.Layer.new_from_drawable(merged, icon)
        icon.insert_layer(layer, None, 0)
        layer.set_name(f"{size}px")
    finally:
        image.delete()


def favicon_image(source: Gimp.Image) -> Gimp.Image:
    """A new image with one square layer per favicon size: how GIMP's ICO export reads it."""
    icon = Gimp.Image.new(max(FAVICON_SIZES), max(FAVICON_SIZES), Gimp.ImageBaseType.RGB)
    try:
        for size in FAVICON_SIZES:
            add_square_icon(icon, source, size)
    except Exception:
        icon.delete()
        raise
    return icon


def save_file(image: Gimp.Image, path: Path) -> int:
    """Save `image` to `path` (format from the extension); return the file's size in bytes."""
    if not Gimp.file_save(
        Gimp.RunMode.NONINTERACTIVE, image, Gio.File.new_for_path(str(path)), None
    ):
        raise CommandError(
            "ExportFailed",
            f"GIMP could not write {path}",
            "Check that the folder can be written to and the file isn't open in another program.",
        )
    return path.stat().st_size


def handle_export_variants(args: JsonDict) -> JsonDict:
    """Save the image (or one layer) as PNGs at several sizes, plus favicon.ico if asked.

    Works on copies: the image itself is unchanged. Every file is checked before the
    first one is written, so a refusal never leaves half the set behind.
    """
    folder = require_path(args.get("folder"), "folder")
    if not folder.is_dir():
        raise CommandError(
            "InvalidArgument", f"the folder {folder} doesn't exist", "Use an existing folder."
        )
    name = read_file_name(args)
    sizes = read_variant_sizes(args)
    transparent, favicon = read_flag(args, "transparent"), read_flag(args, "favicon")
    layer_id = args.get("layer_id")
    if layer_id is not None and (args.get("image_id") is not None or transparent):
        raise CommandError(
            "InvalidArgument",
            "'layer_id' can't be used with 'image_id' or 'transparent'",
            "layer_id saves that layer alone (already without the others); image_id with "
            "transparent saves the image without its bottom layer.",
        )
    targets = [folder / f"{name}-{size}.png" for size in sizes]
    icon_path = folder / "favicon.ico"
    existing = [p for p in [*targets, *([icon_path] if favicon else [])] if p.exists()]
    if existing and not read_flag(args, "overwrite"):
        raise CommandError(
            "FileExists",
            f"{len(existing)} of the files already exist, e.g. {existing[0]}",
            "Pick another name or folder, or pass overwrite=true if replacing them is wanted.",
        )
    layer = find_layer(layer_id) if layer_id is not None else None
    image = layer.get_image() if layer is not None else find_image(args)
    base = image_with_only(layer) if layer is not None else image.duplicate()
    try:
        if transparent:
            bottom = base.get_layers()[-1]
            if len(base.get_layers()) < 2:
                raise CommandError(
                    "InvalidArgument",
                    "transparent leaves out the bottom layer, but it's the image's only layer",
                    "Leave out transparent, or draw the logo on its own layer first.",
                )
            bottom.set_visible(False)
        files: list[JsonDict] = []
        for size, path in zip(sizes, targets, strict=True):
            copy = scaled_copy(base, size)
            try:
                files.append(
                    {
                        "path": str(path),
                        "width": copy.get_width(),
                        "height": copy.get_height(),
                        "bytes": save_file(copy, path),
                    }
                )
            finally:
                copy.delete()
        if favicon:
            icon = favicon_image(base)
            try:
                files.append(
                    {
                        "path": str(icon_path),
                        "sizes": list(FAVICON_SIZES),
                        "bytes": save_file(icon, icon_path),
                    }
                )
            finally:
                icon.delete()
    finally:
        base.delete()
    return {"image_id": image.get_id(), "files": files}


def handle_resize_canvas(args: JsonDict) -> JsonDict:
    """Change the canvas size; layers keep their size and move by offset_x, offset_y."""
    image = find_image(args)
    width = require_size(args.get("width"), "width")
    height = require_size(args.get("height"), "height")
    offset_x = require_int(args.get("offset_x", 0), "offset_x", example=0)
    offset_y = require_int(args.get("offset_y", 0), "offset_y", example=0)
    with one_undo_step(image):
        image.resize(width, height, offset_x, offset_y)
    return {"image_id": image.get_id(), "width": width, "height": height}
