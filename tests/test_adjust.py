"""Color and filter tools (gimp_mcp/tools/adjust.py)."""

from typing import get_args

import pytest
from helpers import ToolCaller, bridge_constant, json_text_of
from mcp.types import ImageContent
from mock_bridge import CANNED_RESULTS, JsonDict, error_reply

from gimp_mcp.tools.adjust import Filter, apply_filter

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("adjust_colors", {"layer_id": 9, "brightness": 10, "contrast": -5.5}),
        ("adjust_colors", {"layer_id": 9, "curve": [[0, 0], [50, 65], [100, 100]]}),
        ("adjust_colors", {"layer_id": 9, "desaturate": True, "posterize": 4}),
        ("apply_filter", {"layer_id": 9, "filter": "gaussian-blur"}),
        ("apply_filter", {"layer_id": 9, "filter": "ripple", "settings": {"amplitude": 10}}),
        ("apply_filter", {"layer_id": 9, "filter": "gaussian-blur", "wrap_edges": True}),
    ],
)
async def test_changing_tools_send_only_what_was_given_and_show_the_image(
    call_tool: ToolCaller, tool: str, args: JsonDict
):
    result, requests = await call_tool(tool, args)

    assert requests[0]["cmd"] == tool
    assert requests[0]["args"] == args  # left-out options aren't sent as null
    assert requests[1]["cmd"] == "export_preview"
    assert requests[1]["args"] == {"image_id": 1}  # the image the layer is in
    assert isinstance(result.content[0], ImageContent)
    assert json_text_of(result)["result"] == CANNED_RESULTS[tool]


async def test_describe_filter_replies_with_json_and_no_picture(call_tool: ToolCaller):
    result, requests = await call_tool("describe_filter", {"filter": "ripple"})

    assert [request["cmd"] for request in requests] == ["describe_filter"]
    assert requests[0]["args"] == {"filter": "ripple"}
    assert not any(isinstance(block, ImageContent) for block in result.content)
    assert json_text_of(result)["result"] == CANNED_RESULTS["describe_filter"]


async def test_filter_errors_come_back_without_a_picture(call_tool: ToolCaller):
    error = {
        "type": "InvalidArgument",
        "message": "ripple has no setting 'size'",
        "hint": "Its settings: amplitude, period, ... (describe_filter explains them).",
    }

    async def refuse(request: JsonDict) -> bytes:
        return error_reply(request, error)

    result, requests = await call_tool(
        "apply_filter",
        {"layer_id": 9, "filter": "ripple", "settings": {"size": 3}},
        reply=refuse,
    )

    assert [request["cmd"] for request in requests] == ["apply_filter"]
    assert json_text_of(result) == {"ok": False, "error": error}


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("adjust_colors", {"brightness": 10}),  # no layer_id
        ("adjust_colors", {"layer_id": 9, "brightness": 101}),
        ("adjust_colors", {"layer_id": 9, "hue": -181}),
        ("adjust_colors", {"layer_id": 9, "posterize": 1}),
        ("adjust_colors", {"layer_id": 9, "threshold": -1}),
        ("adjust_colors", {"layer_id": 9, "colorize_hue": 361}),
        ("adjust_colors", {"layer_id": 9, "curve": [[0, 0]]}),  # one point
        ("adjust_colors", {"layer_id": 9, "curve": [[0, 0, 0], [100, 100, 100]]}),
        ("apply_filter", {"layer_id": 9, "filter": "sepia"}),  # not offered
        ("apply_filter", {"filter": "gaussian-blur"}),  # no layer_id
        ("describe_filter", {"filter": "gegl:ripple"}),  # names go without the prefix
    ],
)
async def test_bad_values_are_refused_before_gimp(call_tool: ToolCaller, tool: str, args: JsonDict):
    result, requests = await call_tool(tool, args)

    assert result.is_error
    assert requests == []


def test_server_and_bridge_offer_the_same_filters():
    # The server's Filter list is what the model may ask for; the bridge's FILTERS is
    # what it will run. A filter in only one of them is refused or never offered.
    assert get_args(Filter) == bridge_constant("FILTERS")


def test_docstring_names_every_filter_wrap_edges_refuses():
    # The bridge refuses wrap_edges for its CENTERED_FILTERS; the docstring is how the
    # model learns which ones, so it must name exactly those (and they must be filters).
    centered = bridge_constant("CENTERED_FILTERS")
    assert isinstance(centered, tuple)
    assert set(centered) <= set(get_args(Filter))
    assert apply_filter.__doc__ is not None
    for name in centered:
        assert name in apply_filter.__doc__
