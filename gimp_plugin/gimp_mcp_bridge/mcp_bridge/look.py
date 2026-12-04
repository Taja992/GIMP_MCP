"""Seeing an image: export_preview (a picture) and get_image_state (JSON)."""

import tempfile
import uuid
from pathlib import Path

import gi

from mcp_bridge.checkpoints import checkpoint_list, load_snapshot
from mcp_bridge.common import (
    CommandError,
    JsonDict,
    color_to_hex,
    find_image,
    find_layer,
    is_vector_shape,
    selection_box,
)
from mcp_bridge.image import image_with_only

# Pick which versions of GIMP's libraries to load *before* importing them.
gi.require_version("Gimp", "3.0")
gi.require_version("Gegl", "0.4")
gi.require_version("Babl", "0.1")
from gi.repository import Gimp, Gio  # noqa: E402  (after require_version)


def handle_export_preview(args: JsonDict) -> JsonDict:
    """Save what the image (or one layer) looks like to a temporary PNG.

    Whole image: visible layers merged, on a duplicate. With "layer_id": only
    that layer, on a canvas the size of its image. With "checkpoint": how the
    image looked at that checkpoint (its snapshot, loaded as a temporary image).
    Either way the user's image and its undo history are untouched. The caller
    reads the file and deletes it.
    """
    layer_id = args.get("layer_id")
    checkpoint = args.get("checkpoint")
    if layer_id is not None and checkpoint is not None:
        raise CommandError(
            "InvalidArgument",
            "give 'layer_id' or 'checkpoint', not both",
            "Layer ids change when a checkpoint is restored, so a checkpoint shows the whole image.",
        )
    if layer_id is not None:
        layer = find_layer(layer_id)
        image = layer.get_image()
        copy = image_with_only(layer)
    else:
        image = find_image(args)
        copy = image.duplicate() if checkpoint is None else load_snapshot(image, checkpoint)
    width, height = copy.get_width(), copy.get_height()  # a checkpoint may have another size
    path = Path(tempfile.gettempdir()) / f"gimp_mcp_preview_{uuid.uuid4().hex}.png"
    try:
        merged = copy.merge_visible_layers(Gimp.MergeType.CLIP_TO_IMAGE)
        if merged is None:  # GIMP returns None when no layer is visible
            raise CommandError(
                "NothingVisible",
                f"image {image.get_id()} has no visible layers",
                "Make at least one layer visible, then try again.",
            )
        # The merged layer only covers the visible content; grow it back to the
        # full canvas so preview pixels line up with image coordinates.
        merged.resize_to_image_size()
        file = Gio.File.new_for_path(str(path))
        if not Gimp.file_save(Gimp.RunMode.NONINTERACTIVE, copy, file, None):
            path.unlink(missing_ok=True)  # don't leave a half-written PNG in the temp folder
            raise CommandError(
                "ExportFailed",
                f"GIMP could not write {path}",
                "The temp folder may be full or locked; try again.",
            )
    finally:
        copy.delete()  # free the duplicate, even if something failed
    result: JsonDict = {
        "image_id": image.get_id(),
        "width": width,
        "height": height,
        "path": str(path),
    }
    if layer_id is not None:
        result["layer_id"] = layer_id
    if checkpoint is not None:
        result["checkpoint"] = checkpoint
    return result


def handle_get_image_state(args: JsonDict) -> JsonDict:
    """Describe an image as JSON: size, layers, selection, colors. Changes nothing."""
    image = find_image(args)
    file = image.get_file()  # None until the image is saved or opened from disk
    return {
        "image_id": image.get_id(),
        "name": image.get_name(),
        "file": file.get_path() if file else None,
        "width": image.get_width(),
        "height": image.get_height(),
        "mode": image.get_base_type().value_nick,  # "rgb", "gray" or "indexed"
        "unsaved_changes": image.is_dirty(),
        "selection": selection_box(image),
        "foreground": color_to_hex(Gimp.context_get_foreground()),
        "background": color_to_hex(Gimp.context_get_background()),
        "selected_layer_ids": [layer.get_id() for layer in image.get_selected_layers()],
        "layers": [describe_layer(layer) for layer in image.get_layers()],  # top first
        "checkpoints": checkpoint_list(image),  # oldest first
        "open_images": [
            {
                "image_id": i.get_id(),
                "name": i.get_name(),
                "width": i.get_width(),
                "height": i.get_height(),
            }
            for i in Gimp.get_images()  # newest first
        ],
    }


def describe_layer(layer: Gimp.Layer) -> JsonDict:
    """One layer as JSON; a group also lists its own layers under "children" (top first)."""
    _, x, y = layer.get_offsets()  # (ok, x, y): position of the layer's top-left corner
    info: JsonDict = {
        "id": layer.get_id(),
        "name": layer.get_name(),
        "visible": layer.get_visible(),
        "opacity": round(layer.get_opacity(), 1),  # 0-100
        "mode": layer.get_mode().value_nick,  # e.g. "normal", "multiply"
        "x": x,
        "y": y,
        "width": layer.get_width(),
        "height": layer.get_height(),
        "has_alpha": layer.has_alpha(),
    }
    if is_vector_shape(layer):  # only on vector layers, like "children" only on groups
        info["vector"] = True
    if layer.is_group():
        info["children"] = [describe_layer(child) for child in layer.get_children()]
    return info
