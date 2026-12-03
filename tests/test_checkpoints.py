"""Checkpoint tools (gimp_mcp/tools/checkpoints.py): checkpoint, restore."""

import pytest
from helpers import ToolCaller, bridge_constant, json_text_of
from mcp.types import ImageContent
from mock_bridge import CANNED_RESULTS, JsonDict, error_reply

from gimp_mcp.tools.checkpoints import MAX_CHECKPOINTS, checkpoint

pytestmark = pytest.mark.anyio


async def test_checkpoint_sends_only_what_was_given(call_tool: ToolCaller):
    result, requests = await call_tool("checkpoint", {"name": "before shadow"})

    assert requests == [
        {"id": requests[0]["id"], "cmd": "checkpoint", "args": {"name": "before shadow"}}
    ]
    assert result.structured_content == {"ok": True, "result": CANNED_RESULTS["checkpoint"]}


async def test_checkpoint_needs_no_arguments(call_tool: ToolCaller):
    _, requests = await call_tool("checkpoint", {})

    assert requests[0]["args"] == {}  # the bridge numbers it and picks the newest image


async def test_restore_replies_with_a_picture_of_that_image(call_tool: ToolCaller):
    result, requests = await call_tool("restore", {"name": "before shadow", "image_id": 1})

    assert [request["cmd"] for request in requests] == ["restore", "export_preview"]
    assert requests[0]["args"] == {"name": "before shadow", "image_id": 1}
    assert requests[1]["args"] == {"image_id": 1}  # the restored image, not a guess
    assert isinstance(result.content[0], ImageContent)
    assert json_text_of(result)["result"] == CANNED_RESULTS["restore"]


async def test_restore_errors_come_back_without_a_picture(call_tool: ToolCaller):
    error = {
        "type": "InvalidArgument",
        "message": "image 1 has no checkpoint named 'old'",
        "hint": "Its checkpoints: before shadow.",
    }

    async def refuse(request: JsonDict) -> bytes:
        return error_reply(request, error)

    result, requests = await call_tool("restore", {"name": "old"}, reply=refuse)

    assert len(requests) == 1
    assert json_text_of(result) == {"ok": False, "error": error}


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("checkpoint", {"name": ""}),
        ("checkpoint", {"name": "x" * 101}),
        ("restore", {}),  # which checkpoint is required
        ("restore", {"name": ""}),
    ],
)
async def test_bad_values_are_refused_before_gimp(call_tool: ToolCaller, tool: str, args: JsonDict):
    result, requests = await call_tool(tool, args)

    assert result.is_error
    assert requests == []


def test_the_checkpoint_limit_matches_the_bridge_and_the_docstring():
    assert bridge_constant("MAX_CHECKPOINTS") == MAX_CHECKPOINTS
    assert f"newest {MAX_CHECKPOINTS}" in (checkpoint.__doc__ or "")
