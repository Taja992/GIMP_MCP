"""Discovery: search_procedures finds GIMP's script functions, call_procedure runs one.

GIMP's procedure database (PDB) holds about 1,000 procedures: GIMP's own functions,
its plug-ins and Script-Fu scripts. Most have no tool of their own here; this is how
the model finds and uses them. The bridge hides procedures that run code, quit GIMP,
throw away images, change GIMP's saved settings or the user's own resources, or only
open a window, and refuses to call them.
"""

from typing import Annotated, Any

from mcp.server.mcpserver import Context, Image
from pydantic import Field

from gimp_mcp.app import AppContext, JsonDict, call_bridge, server
from gimp_mcp.tools.look import reply_with_picture

MAX_SEARCH_RESULTS = 15  # per search; the bridge has the same limit
# A procedure name with one of these words leaves the image as it is (it looks, or saves
# a file): no picture after call_procedure.
READING_WORDS = ("get", "is", "has", "export", "save")


@server.tool()
async def search_procedures(
    ctx: Context[AppContext],
    query: Annotated[
        str,
        Field(
            min_length=1,
            max_length=200,
            description='Words, e.g. "drop shadow", or an exact name like "plug-in-autocrop".',
        ),
    ],
) -> JsonDict:
    """Find GIMP procedures (script functions) by words, or describe one by its name.

    For things no other tool does. Words: lists procedures whose name,
    description or menu path contains every word (any case; "drop shadow"
    also finds "drop-shadow"), names that match first, at most 15, plus the
    total. An exact name: its full description instead, with every argument
    (name, kind, default, range or choices) and what it returns.

    GEGL filters (blur, noise, emboss...) are not procedures: see apply_filter.

    Words reply: {"ok": true, "result": {"query", "total", "procedures":
    [{"name", "description", "menu"}, ...], "note"?}}. Name reply:
    {"ok": true, "result": {"procedure": {"name", "description", "help",
    "type", "menu", "image_types", "deprecated", "arguments": [...],
    "returns": [...]}}}. Avoid procedures marked "deprecated": true.
    """
    return await call_bridge(ctx, "search_procedures", {"query": query})


def only_reads(name: str) -> bool:
    """True for procedures whose name says the image stays as it is (gimp-image-get-width)."""
    return any(word in name.split("-") for word in READING_WORDS)


@server.tool()
async def call_procedure(
    ctx: Context[AppContext],
    name: Annotated[
        str,
        Field(min_length=1, max_length=200, description='Exact name, e.g. "gimp-image-flip".'),
    ],
    args: Annotated[
        dict[str, Any],
        Field(description='Arguments by name, e.g. {"image": 1, "flip-type": "horizontal"}.'),
    ] = {},  # noqa: B006  (pydantic copies defaults; never changed here)
    overwrite: Annotated[
        bool, Field(description="Let a save/export procedure replace an existing file.")
    ] = False,
) -> list[Image | str] | JsonDict:
    """Run one GIMP procedure (from search_procedures) for things no other tool does.

    Look it up first: search_procedures with its exact name lists the
    arguments. Values: images, layers, channels and paths by id; a list of
    layer ids for "drawables"; files as full paths; colors as hex; choices
    by name; brushes, fonts, patterns, gradients, palettes by name; number
    lists as [..]. Left-out arguments keep their defaults; run-mode is always
    non-interactive. Values outside an argument's range are refused (GIMP
    would ignore them). A save/export procedure refuses an existing file
    unless overwrite=true. Changes to an image are one undo step.

    Replies {"ok": true, "result": {"name", "returned": {name: value}
    (images and layers as ids), "image_id"?}}, plus a small picture when it
    may have changed an image (not for get/is/has/export/save procedures).
    """
    reply = await call_bridge(
        ctx, "call_procedure", {"name": name, "args": args, "overwrite": overwrite}
    )
    if not reply["ok"] or "image_id" not in reply["result"] or only_reads(name):
        return reply
    return await reply_with_picture(ctx, reply, image_id=reply["result"]["image_id"])
