"""Discovery tools (gimp_mcp/tools/procedures.py): search_procedures, call_procedure."""

import pytest
from helpers import ToolCaller, bridge_constant, json_text_of
from mcp.types import ImageContent
from mock_bridge import CANNED_RESULTS, JsonDict, error_reply, ok_reply

from gimp_mcp.tools.procedures import MAX_SEARCH_RESULTS, only_reads, search_procedures

pytestmark = pytest.mark.anyio

# Procedures that would get around GIMP_MCP_ALLOW_PYTHON (they run code or accept it
# over a socket), end GIMP, or throw away an image with no undo. The bridge must never
# show or call them.
MUST_STAY_HIDDEN = (
    "python-fu-eval",
    "python-fu-console",
    "plug-in-script-fu-eval",
    "plug-in-script-fu-console",
    "plug-in-script-fu-text-console",
    "plug-in-script-fu-server",
    "gimp-quit",
    "gimp-image-delete",
    "gimp-display-delete",
    # GIMP's settings and the user's own files: gimprc-set could point plug-in-path at a
    # folder the model exported a script to, which GIMP would then run at its next start.
    "gimp-gimprc-set",
    "gimp-attach-parasite",
    "gimp-detach-parasite",
    "gimp-unit-new",
    "gimp-resource-delete",
    "gimp-resource-rename",
)


async def test_search_sends_the_query(call_tool: ToolCaller):
    result, requests = await call_tool("search_procedures", {"query": "drop shadow"})

    assert requests == [
        {"id": requests[0]["id"], "cmd": "search_procedures", "args": {"query": "drop shadow"}}
    ]
    assert result.structured_content == {
        "ok": True,
        "result": CANNED_RESULTS["search_procedures"],
    }


@pytest.mark.parametrize("args", [{}, {"query": ""}, {"query": "x" * 201}])
async def test_bad_queries_are_refused_before_gimp(call_tool: ToolCaller, args: JsonDict):
    result, requests = await call_tool("search_procedures", args)

    assert result.is_error
    assert requests == []


def test_the_search_limits_match_the_bridge_and_the_docstring():
    assert bridge_constant("MAX_SEARCH_RESULTS") == MAX_SEARCH_RESULTS
    assert bridge_constant("MAX_QUERY_LENGTH") == 200  # the Field's max_length
    assert f"at most {MAX_SEARCH_RESULTS}" in (search_procedures.__doc__ or "")


@pytest.mark.parametrize("name", MUST_STAY_HIDDEN)
def test_code_runners_and_quit_stay_hidden(name: str):
    hidden = bridge_constant("HIDDEN_PROCEDURES")
    prefixes = bridge_constant("HIDDEN_PREFIXES")

    assert isinstance(hidden, tuple) and isinstance(prefixes, tuple)
    assert name in hidden or name.startswith(prefixes)


def test_the_bridge_itself_stays_hidden():
    prefixes = bridge_constant("HIDDEN_PREFIXES")
    start = bridge_constant("START_PROCEDURE")

    assert isinstance(prefixes, tuple) and isinstance(start, str)
    assert start.startswith(prefixes)  # a model must not start a second bridge


async def test_call_sends_name_args_and_overwrite(call_tool: ToolCaller):
    args = {"image": 1, "flip-type": "horizontal"}
    _, requests = await call_tool("call_procedure", {"name": "gimp-image-flip", "args": args})

    assert requests[0]["cmd"] == "call_procedure"
    assert requests[0]["args"] == {"name": "gimp-image-flip", "args": args, "overwrite": False}


async def test_call_that_changed_an_image_replies_with_its_picture(call_tool: ToolCaller):
    result, requests = await call_tool("call_procedure", {"name": "gimp-image-flip"})

    assert [request["cmd"] for request in requests] == ["call_procedure", "export_preview"]
    assert requests[1]["args"] == {"image_id": 1}  # the image the procedure worked on
    assert isinstance(result.content[0], ImageContent)
    assert json_text_of(result)["result"] == CANNED_RESULTS["call_procedure"]


async def test_reading_procedures_reply_without_a_picture(call_tool: ToolCaller):
    returned = {"name": "gimp-image-get-width", "returned": {"width": 512}, "image_id": 1}

    async def width(request: JsonDict) -> bytes:
        return ok_reply(request, returned)

    result, requests = await call_tool(
        "call_procedure", {"name": "gimp-image-get-width", "args": {"image": 1}}, reply=width
    )

    assert len(requests) == 1
    assert json_text_of(result) == {"ok": True, "result": returned}


async def test_calls_without_an_image_reply_without_a_picture(call_tool: ToolCaller):
    returned = {"name": "gimp-context-set-opacity", "returned": {}}

    async def no_image(request: JsonDict) -> bytes:
        return ok_reply(request, returned)

    result, requests = await call_tool(
        "call_procedure", {"name": "gimp-context-set-opacity"}, reply=no_image
    )

    assert len(requests) == 1
    assert json_text_of(result) == {"ok": True, "result": returned}


async def test_call_errors_come_back_without_a_picture(call_tool: ToolCaller):
    error = {
        "type": "InvalidArgument",
        "message": "'opacity' must be from 0 to 100, not 500",
        "hint": "GIMP would ignore a value outside the range and keep the old one.",
    }

    async def refuse(request: JsonDict) -> bytes:
        return error_reply(request, error)

    result, requests = await call_tool(
        "call_procedure", {"name": "gimp-context-set-opacity"}, reply=refuse
    )

    assert len(requests) == 1
    assert json_text_of(result) == {"ok": False, "error": error}


@pytest.mark.parametrize("args", [{}, {"name": ""}, {"name": "gimp-image-flip", "args": [1]}])
async def test_bad_calls_are_refused_before_gimp(call_tool: ToolCaller, args: JsonDict):
    result, requests = await call_tool("call_procedure", args)

    assert result.is_error
    assert requests == []


@pytest.mark.parametrize(
    ("name", "reads"),
    [
        ("gimp-image-get-width", True),
        ("gimp-item-is-layer", True),
        ("gimp-drawable-has-alpha", True),
        ("file-png-export", True),  # saving leaves the image as it is
        ("gimp-file-save", True),
        ("file-png-load", False),
        ("gimp-image-flip", False),
        ("script-fu-drop-shadow", False),
        ("gimp-image-history-pop", False),  # "is" only as a whole word
    ],
)
def test_only_reads_goes_by_whole_words(name: str, reads: bool):
    assert only_reads(name) is reads


def test_the_bridge_asks_before_saving_over_files():
    words = bridge_constant("WRITING_WORDS")

    assert isinstance(words, tuple)
    assert {"export", "save"} <= set(words)
