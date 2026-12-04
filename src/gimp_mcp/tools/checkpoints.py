"""Going back: checkpoint (save a snapshot of an image) and restore (return to one).

GIMP has no undo a plug-in can call, so this is the undo the model gets. The bridge
saves a copy of the image as an XCF file; restore loads it back into the same image
(same id and window) as one undo step, so Ctrl+Z in GIMP takes a restore back.
get_image_state lists an image's checkpoints.
"""

from typing import Annotated

from mcp.server.mcpserver import Context, Image
from pydantic import Field

from gimp_mcp.app import MAX_NAME_LENGTH, AppContext, JsonDict, call_bridge, given_args, server
from gimp_mcp.tools.look import run_and_show

MAX_CHECKPOINTS = 10  # per image; the bridge drops the oldest (it has the same limit)


@server.tool()
async def checkpoint(
    ctx: Context[AppContext],
    name: Annotated[
        str | None,
        Field(
            min_length=1,
            max_length=MAX_NAME_LENGTH,
            description='A short name, e.g. "before shadow". Leave out for 1, 2, 3...',
        ),
    ] = None,
    image_id: Annotated[
        int | None, Field(description="Image to save. Leave out for the newest.")
    ] = None,
) -> JsonDict:
    """Save a snapshot of an image now, to go back to later with restore.

    Take one before a change you might want to undo (a filter, a big
    adjustment, deleting or merging layers). The image itself is not changed.
    The same name again replaces that checkpoint. Only the newest 10
    checkpoints of an image are kept; a "note" says if an older one was
    dropped. They last until the GIMP bridge stops.

    Returns {"ok": true, "result": {"image_id", "name", "replaced", "bytes",
    "checkpoints": [{"name", "time", "bytes"}, ...] oldest first}}.
    get_image_state lists them too.
    """
    return await call_bridge(ctx, "checkpoint", given_args(name=name, image_id=image_id))


@server.tool()
async def restore(
    ctx: Context[AppContext],
    name: Annotated[
        str,
        Field(
            min_length=1, max_length=MAX_NAME_LENGTH, description="The checkpoint to go back to."
        ),
    ],
    image_id: Annotated[
        int | None, Field(description="Image to restore. Leave out for the newest.")
    ] = None,
) -> list[Image | str] | JsonDict:
    """Put an image back exactly as it was at one of its checkpoints.

    Size, layers (names, order, groups, text, vector shapes), paths and the
    selection come back; everything done after the checkpoint is gone. The
    image keeps its id, but every layer gets a NEW id: use the ids from this
    reply (or get_image_state), not older ones. The checkpoint stays, so it
    can be restored again. The user can take a restore back with Ctrl+Z.

    Replies with a small picture plus JSON text: {"ok": true, "result":
    {"image_id", "name", "width", "height", "layers": [{"layer_id",
    "layer_name"}, ...] top first, "selection"}, "preview", "next"}.
    """
    return await run_and_show(ctx, "restore", given_args(name=name, image_id=image_id))
