"""execute_python sends back a small picture of the newest image after each run."""

import pytest
from helpers import ToolCaller, json_text_of
from mcp.types import ImageContent
from mock_bridge import (
    PREVIEW_SIZE,
    JsonDict,
    error_reply,
    export_preview_result,
    ok_reply,
    replying_to,
    write_temp_png,
)

from gimp_mcp.app import MAX_ROUNDS
from gimp_mcp.config import DEFAULT_PREVIEW_SIZE
from gimp_mcp.guidance import auto_preview_text
from gimp_mcp.tools.look import auto_preview_size

pytestmark = pytest.mark.anyio

CODE = {"code": "x = 1"}


async def test_successful_run_comes_back_with_a_picture(call_tool: ToolCaller):
    result, requests = await call_tool("execute_python", CODE)

    assert [request["cmd"] for request in requests] == ["execute_python", "export_preview"]
    assert requests[1]["args"] == {}  # the newest open image
    assert isinstance(result.content[0], ImageContent)
    info = json_text_of(result)
    assert info["result"] == {"output": "hi\n", "result": 42}  # the code's own reply is kept
    assert info["preview"]["image_id"] == 1
    assert info["preview"]["preview_width"] == PREVIEW_SIZE[0]  # 400 px: never enlarged
    assert info["next"] == auto_preview_text(1, MAX_ROUNDS, newest=True)


async def test_big_image_is_shrunk_to_the_small_size(call_tool: ToolCaller):
    big = (2048, 1024)

    async def big_export(request: JsonDict) -> bytes:
        return ok_reply(request, export_preview_result(write_temp_png(big), big))

    result, _ = await call_tool(
        "execute_python", CODE, reply=replying_to("export_preview", big_export)
    )

    preview = json_text_of(result)["preview"]
    assert (preview["preview_width"], preview["preview_height"]) == (
        auto_preview_size(DEFAULT_PREVIEW_SIZE),
        256,
    )
    assert preview["scale"] == 4.0


async def test_no_open_image_means_no_picture_and_no_error(call_tool: ToolCaller):
    async def no_image(request: JsonDict) -> bytes:
        return error_reply(
            request, {"type": "NoImage", "message": "no image is open", "hint": "..."}
        )

    result, _ = await call_tool(
        "execute_python", CODE, reply=replying_to("export_preview", no_image)
    )

    assert not any(isinstance(block, ImageContent) for block in result.content)
    info = json_text_of(result)
    assert info["ok"] is True  # the code ran fine; there was just nothing to show
    assert info["no_preview"] == "no image is open"
    assert "next" not in info


async def test_failed_run_has_no_picture(call_tool: ToolCaller):
    async def code_fails(request: JsonDict) -> bytes:
        error = {"type": "NameError", "message": "name 'y' is not defined", "hint": "line 1"}
        return error_reply(request, error)

    result, requests = await call_tool("execute_python", CODE, reply=code_fails)

    assert [request["cmd"] for request in requests] == ["execute_python"]  # no preview asked
    assert json_text_of(result)["error"]["type"] == "NameError"
