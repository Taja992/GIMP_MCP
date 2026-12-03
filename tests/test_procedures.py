"""Discovery tools (gimp_mcp/tools/procedures.py): search_procedures."""

import pytest
from helpers import ToolCaller, bridge_constant
from mock_bridge import CANNED_RESULTS, JsonDict

from gimp_mcp.tools.procedures import MAX_SEARCH_RESULTS, search_procedures

pytestmark = pytest.mark.anyio

# Procedures that would get around GIMP_MCP_ALLOW_PYTHON (they run code or accept it
# over a socket), or end GIMP. The bridge must never show or call them.
MUST_STAY_HIDDEN = (
    "python-fu-eval",
    "python-fu-console",
    "plug-in-script-fu-eval",
    "plug-in-script-fu-console",
    "plug-in-script-fu-text-console",
    "plug-in-script-fu-server",
    "gimp-quit",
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
