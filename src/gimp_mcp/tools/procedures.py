"""Discovery: search_procedures finds GIMP's script functions and describes one.

GIMP's procedure database (PDB) holds about 1,000 procedures: GIMP's own functions,
its plug-ins and Script-Fu scripts. Most have no tool of their own here; this is how
the model finds them. Read-only: nothing is run. The bridge hides procedures that run
code, quit GIMP or only open a window (call_procedure will refuse the same ones).
"""

from typing import Annotated

from mcp.server.mcpserver import Context
from pydantic import Field

from gimp_mcp.app import AppContext, JsonDict, call_bridge, server

MAX_SEARCH_RESULTS = 15  # per search; the bridge has the same limit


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
