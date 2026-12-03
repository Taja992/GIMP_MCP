"""Selection tools (gimp_mcp/tools/select.py): select_region, select_by_color."""

import pytest
from helpers import ToolCaller
from mock_bridge import CANNED_RESULTS, JsonDict, error_reply

pytestmark = pytest.mark.anyio


async def test_select_region_sends_the_box_and_returns_the_selection(call_tool: ToolCaller):
    box = {"shape": "rectangle", "x": 10, "y": 20, "width": 30, "height": 40}
    result, requests = await call_tool("select_region", box)

    assert requests == [
        {"id": requests[0]["id"], "cmd": "select_region", "args": {**box, "operation": "replace"}}
    ]
    assert result.structured_content == {"ok": True, "result": CANNED_RESULTS["select_region"]}


async def test_select_region_needs_no_box_for_all_none_invert(call_tool: ToolCaller):
    _, requests = await call_tool("select_region", {"shape": "invert"})

    assert requests[0]["args"] == {"shape": "invert", "operation": "replace"}


async def test_select_by_color_sends_only_what_was_given(call_tool: ToolCaller):
    _, requests = await call_tool("select_by_color", {"x": 2, "y": 2})

    assert requests[0]["args"] == {"x": 2, "y": 2, "threshold": 15, "operation": "replace"}


async def test_selection_errors_are_passed_on(call_tool: ToolCaller):
    error = {"type": "InvalidArgument", "message": "give either 'color' or 'x' and 'y'"}

    async def refuse(request: JsonDict) -> bytes:
        return error_reply(request, error)

    result, _ = await call_tool("select_by_color", {"color": "#fff", "x": 1}, reply=refuse)

    assert result.structured_content == {"ok": False, "error": error}


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("select_region", {"shape": "star"}),
        ("select_region", {"shape": "all", "operation": "xor"}),
        ("select_region", {"shape": "rectangle", "width": 0}),
        ("select_by_color", {"color": "white"}),
        ("select_by_color", {"color": "#fff", "threshold": 256}),
    ],
)
async def test_bad_values_are_refused_before_gimp(call_tool: ToolCaller, tool: str, args: JsonDict):
    result, requests = await call_tool(tool, args)

    assert result.is_error
    assert requests == []
