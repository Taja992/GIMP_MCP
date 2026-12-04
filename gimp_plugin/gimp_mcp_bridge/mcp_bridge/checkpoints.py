"""Going back: checkpoint and restore (snapshots saved as XCF)."""

import shutil
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import gi

from mcp_bridge.common import (
    PORT,
    CommandError,
    JsonDict,
    find_image,
    one_undo_step,
    read_name,
    selection_box,
)
from mcp_bridge.image import save_file

# Pick which versions of GIMP's libraries to load *before* importing them.
gi.require_version("Gimp", "3.0")
gi.require_version("Gegl", "0.4")
gi.require_version("Babl", "0.1")
from gi.repository import Babl, Gegl, Gimp, Gio  # noqa: E402  (after require_version)

# GIMP has no undo a plug-in can call, so going back works through snapshots: an XCF
# file of a *copy* of the image (saving the image itself would mark it as saved and
# rename it to the snapshot file; verified). They last only while this bridge runs
# (GIMP reuses image ids after a restart, so an old snapshot could match the wrong
# image), in a folder per port, so a test bridge never deletes the real bridge's files.

MAX_CHECKPOINTS = 10  # per image; the oldest is dropped (server: same)
CHECKPOINT_FOLDER = Path(tempfile.gettempdir()) / f"gimp_mcp_checkpoints_{PORT}"


@dataclass(frozen=True)
class Checkpoint:
    """One saved snapshot of an image."""

    path: Path  # the XCF file in CHECKPOINT_FOLDER
    time: str  # local time it was taken, e.g. "14:03:22"
    bytes: int  # size of the file


# image id -> checkpoint name -> checkpoint, oldest first (dicts keep insertion order).
# Module state is fine here: every bridge run is a fresh plug-in process.
CHECKPOINTS: dict[int, dict[str, Checkpoint]] = {}


def clear_checkpoints() -> None:
    """Forget every checkpoint and delete the files (when the bridge starts and stops)."""
    CHECKPOINTS.clear()
    shutil.rmtree(CHECKPOINT_FOLDER, ignore_errors=True)


def all_layers(layers: list[Gimp.Layer]) -> list[Gimp.Layer]:
    """Every layer, top first, a group's own layers right after the group."""
    found = []
    for layer in layers:
        found.append(layer)
        if layer.is_group():
            found += all_layers(layer.get_children())
    return found


def vector_paths(image: Gimp.Image) -> list[tuple[Gimp.VectorLayer, Gimp.Path]]:
    """Each vector layer with the path its shape comes from."""
    return [
        (layer, layer.get_path())
        for layer in all_layers(image.get_layers())
        if isinstance(layer, Gimp.VectorLayer) and layer.get_path() is not None
    ]


def save_snapshot(image: Gimp.Image, path: Path) -> int:
    """Save a copy of `image` as XCF; the image keeps its file name and unsaved mark."""
    copy = image.duplicate()  # briefly the "newest image" too, so it must always go again
    try:
        # duplicate() adds " copy" to the paths of vector layers (verified): undo that.
        for (_, original), (_, copied) in zip(vector_paths(image), vector_paths(copy), strict=True):
            copied.set_name(original.get_name())
        return save_file(copy, path)
    finally:
        copy.delete()


def next_checkpoint_name(saved: dict[str, Checkpoint]) -> str:
    """The next number as a name: one more than the highest number used so far."""
    numbers = [int(name) for name in saved if name.isdigit()]
    return str(max(numbers, default=0) + 1)


def checkpoint_list(image: Gimp.Image) -> list[JsonDict]:
    """The image's checkpoints, oldest first, as get_image_state lists them."""
    saved = CHECKPOINTS.get(image.get_id(), {})
    return [
        {"name": name, "time": checkpoint.time, "bytes": checkpoint.bytes}
        for name, checkpoint in saved.items()
    ]


def handle_checkpoint(args: JsonDict) -> JsonDict:
    """Save a snapshot of an image to go back to later with restore. Changes nothing."""
    image = find_image(args)
    saved = CHECKPOINTS.setdefault(image.get_id(), {})
    name = read_name(args) or next_checkpoint_name(saved)
    CHECKPOINT_FOLDER.mkdir(parents=True, exist_ok=True)
    path = CHECKPOINT_FOLDER / f"{image.get_id()}_{uuid.uuid4().hex[:8]}.xcf"
    size = save_snapshot(image, path)

    replaced = saved.pop(name, None)  # the same name again: the new one replaces it
    if replaced is not None:
        replaced.path.unlink(missing_ok=True)
    saved[name] = Checkpoint(path, time.strftime("%H:%M:%S"), size)
    dropped = []
    while len(saved) > MAX_CHECKPOINTS:
        oldest = next(iter(saved))
        saved.pop(oldest).path.unlink(missing_ok=True)
        dropped.append(oldest)

    result: JsonDict = {
        "image_id": image.get_id(),
        "name": name,
        "replaced": replaced is not None,
        "bytes": size,
        "checkpoints": checkpoint_list(image),
    }
    if dropped:
        result["note"] = (
            f"Only the newest {MAX_CHECKPOINTS} checkpoints of an image are kept; dropped: "
            + ", ".join(dropped)
        )
    return result


def find_checkpoint(image: Gimp.Image, name: object) -> Checkpoint:
    """The image's checkpoint called `name`, or a helpful error."""
    saved = CHECKPOINTS.get(image.get_id(), {})
    if not isinstance(name, str) or name not in saved:
        names = ", ".join(saved)
        raise CommandError(
            "InvalidArgument",
            f"image {image.get_id()} has no checkpoint named {name!r}",
            f"Its checkpoints: {names}." if names else "It has none yet: call checkpoint first.",
        )
    checkpoint = saved[name]
    if not checkpoint.path.exists():  # e.g. a temp-folder cleanup removed it
        del saved[name]
        raise CommandError(
            "CheckpointMissing",
            f"the file of checkpoint {name!r} is gone",
            "Take a new checkpoint before the next risky change.",
        )
    return checkpoint


def load_snapshot(image: Gimp.Image, name: object) -> Gimp.Image:
    """Open the image's checkpoint called `name` as a temporary image (caller deletes it)."""
    checkpoint = find_checkpoint(image, name)
    file = Gio.File.new_for_path(str(checkpoint.path))
    snapshot = Gimp.file_load(Gimp.RunMode.NONINTERACTIVE, file)
    if snapshot is None:  # GIMP returns None (no exception) for a damaged file
        raise CommandError(
            "CheckpointMissing",
            f"the file of checkpoint {name!r} can't be read (damaged)",
            "Take a new checkpoint before the next risky change.",
        )
    return snapshot


def check_mode_can_change(image: Gimp.Image, snapshot: Gimp.Image) -> None:
    """Refuse before anything changes if the image can't get the snapshot's mode back."""
    wanted = snapshot.get_base_type()
    if wanted == Gimp.ImageBaseType.INDEXED and image.get_base_type() != wanted:
        raise CommandError(
            "ModeChanged",
            "this checkpoint is an indexed image and the image isn't indexed any more",
            "Convert the image back to indexed colors (Image > Mode > Indexed), then restore.",
        )


def match_mode(image: Gimp.Image, snapshot: Gimp.Image) -> None:
    """Give `image` the snapshot's color mode and precision (e.g. after a grayscale change)."""
    wanted = snapshot.get_base_type()
    if image.get_base_type() != wanted:
        if wanted == Gimp.ImageBaseType.RGB:
            image.convert_rgb()
        else:  # GRAY; INDEXED was refused by check_mode_can_change
            image.convert_grayscale()
    if image.get_precision() != snapshot.get_precision():
        image.convert_precision(snapshot.get_precision())


def pair_up(original: Gimp.Layer, copy: Gimp.Layer, copies: dict[int, Gimp.Layer]) -> None:
    """Give `copy` (and its children) the original names back; remember who is whose copy.

    Copying a layer into another image adds " copy" to its name (verified).
    """
    copy.set_name(original.get_name())
    copies[original.get_id()] = copy
    if original.is_group():
        for child, child_copy in zip(original.get_children(), copy.get_children(), strict=True):
            pair_up(child, child_copy, copies)


def copy_selection(snapshot: Gimp.Image, image: Gimp.Image) -> None:
    """Make the image's selection exactly the snapshot's, soft edges included.

    The bytes are copied as they are, each side keeping its own format name: an XCF
    reloads a "Y u8" selection's bytes labelled "Y' u8" (verified), so a normal GEGL
    copy would "convert" them and darken soft edges (52 became 9).
    """
    Gimp.Selection.none(image)  # also: writing to the selection isn't limited by itself
    if Gimp.Selection.is_empty(snapshot):
        return
    rect = Gegl.Rectangle.new(0, 0, image.get_width(), image.get_height())
    source = snapshot.get_selection()
    data = source.get_buffer().get(
        rect, 1.0, Babl.get_name(source.get_format()), Gegl.AbyssPolicy.NONE
    )
    target = image.get_selection()
    shadow = target.get_shadow_buffer()
    shadow.set(rect, Babl.get_name(target.get_format()), data)
    shadow.flush()
    target.merge_shadow(True)  # True = undoable
    target.update(0, 0, image.get_width(), image.get_height())


def restore_from(image: Gimp.Image, snapshot: Gimp.Image) -> None:
    """Make `image` look like `snapshot`: size, mode, layers, paths, selection.

    The image keeps its id and its window; layers are copies, so they get new ids.
    """
    check_mode_can_change(image, snapshot)
    for layer in image.get_layers():
        image.remove_layer(layer)
    for path in image.get_paths():
        image.remove_path(path)
    match_mode(image, snapshot)
    image.resize(snapshot.get_width(), snapshot.get_height(), 0, 0)

    copies: dict[int, Gimp.Layer] = {}
    for position, layer in enumerate(snapshot.get_layers()):
        copy = Gimp.Layer.new_from_drawable(layer, image)  # groups come with their children
        image.insert_layer(copy, None, position)
        pair_up(layer, copy, copies)
    image.set_selected_layers([copies[layer.get_id()] for layer in snapshot.get_selected_layers()])

    # A vector layer's copy brought its path along, named "<name> copy" (verified); the
    # other paths come across as SVG text (paths can't be copied between images).
    # Bottom first, because each import goes on top.
    for layer, path in vector_paths(snapshot):
        copies[layer.get_id()].get_path().set_name(path.get_name())
    owned = {path.get_id() for _, path in vector_paths(snapshot)}
    for path in reversed(snapshot.get_paths()):
        if path.get_id() not in owned:
            svg = snapshot.export_path_to_string(path)
            image.import_paths_from_string(svg, len(svg.encode()), False, False)
    copy_selection(snapshot, image)


def handle_restore(args: JsonDict) -> JsonDict:
    """Bring an image back to one of its checkpoints, in place, as one undo step."""
    image = find_image(args)
    snapshot = load_snapshot(image, args.get("name"))
    try:
        with one_undo_step(image):
            restore_from(image, snapshot)
    finally:
        snapshot.delete()
    return {
        "image_id": image.get_id(),
        "name": args["name"],
        "width": image.get_width(),
        "height": image.get_height(),
        # New ids: the layers are copies. Same keys as changed_layer() (layer_id, layer_name).
        "layers": [
            {"layer_id": layer.get_id(), "layer_name": layer.get_name()}
            for layer in all_layers(image.get_layers())
        ],
        "selection": selection_box(image),
    }
