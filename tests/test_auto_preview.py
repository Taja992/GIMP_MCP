"""execute_python sends back a small picture of the newest image after each run."""

import json
from collections.abc import Awaitable, Callable

import pytest
from mcp import Client
from mcp.types import ImageContent, TextContent
from mock_bridge import (
    PREVIEW_SIZE,
    JsonDict,
    MockBridge,
    export_preview_result,
    standard_reply,
    write_temp_png,
)

from gimp_mcp.guidance import auto_preview_text
from gimp_mcp.server import AUTO_PREVIEW_SIZE, MAX_ROUNDS, server

pytestmark = pytest.mark.anyio

Reply = Callable[[JsonDict], Awaitable[bytes | None]]


def json_text_of(result) -> JsonDict:
    [text] = [block for block in result.content if isinstance(block, TextContent)]
    return json.loads(text.text)


def answer(request: JsonDict, **fields) -> bytes:
    return json.dumps({"id": request["id"], **fields}).encode()


async def run_code_against(reply: Reply, monkeypatch: pytest.MonkeyPatch):
    """Call execute_python against a mock bridge answering with `reply`; return result and requests."""
    plugin = MockBridge(reply)
    await plugin.start()
    try:
        monkeypatch.setenv("GIMP_MCP_PORT", str(plugin.port))
        async with Client(server, raise_exceptions=True) as client:
            result = await client.call_tool("execute_python", {"code": "x = 1"})
        return result, plugin.requests
    finally:
        await plugin.stop()


async def test_successful_run_comes_back_with_a_picture(monkeypatch: pytest.MonkeyPatch):
    result, requests = await run_code_against(standard_reply, monkeypatch)

    assert [request["cmd"] for request in requests] == ["execute_python", "export_preview"]
    assert requests[1]["args"] == {}  # the newest open image
    assert isinstance(result.content[0], ImageContent)
    info = json_text_of(result)
    assert info["result"] == {"output": "hi\n", "result": 42}  # the code's own reply is kept
    assert info["preview"]["image_id"] == 1
    assert info["preview"]["preview_width"] == PREVIEW_SIZE[0]  # 400 px: never enlarged
    assert info["next"] == auto_preview_text(1, MAX_ROUNDS)


async def test_big_image_is_shrunk_to_the_small_size(monkeypatch: pytest.MonkeyPatch):
    big = (2048, 1024)

    async def reply(request: JsonDict) -> bytes | None:
        if request["cmd"] == "export_preview":
            return answer(request, ok=True, result=export_preview_result(write_temp_png(big), big))
        return await standard_reply(request)

    result, _ = await run_code_against(reply, monkeypatch)

    preview = json_text_of(result)["preview"]
    assert (preview["preview_width"], preview["preview_height"]) == (AUTO_PREVIEW_SIZE, 256)
    assert preview["scale"] == 4.0


async def test_no_open_image_means_no_picture_and_no_error(monkeypatch: pytest.MonkeyPatch):
    async def reply(request: JsonDict) -> bytes | None:
        if request["cmd"] == "export_preview":
            error = {"type": "NoImage", "message": "no image is open", "hint": "..."}
            return answer(request, ok=False, error=error)
        return await standard_reply(request)

    result, _ = await run_code_against(reply, monkeypatch)

    assert not any(isinstance(block, ImageContent) for block in result.content)
    info = json_text_of(result)
    assert info["ok"] is True  # the code ran fine; there was just nothing to show
    assert info["no_preview"] == "no image is open"
    assert "next" not in info


async def test_failed_run_has_no_picture(monkeypatch: pytest.MonkeyPatch):
    async def reply(request: JsonDict) -> bytes | None:
        error = {"type": "NameError", "message": "name 'y' is not defined", "hint": "line 1"}
        return answer(request, ok=False, error=error)

    result, requests = await run_code_against(reply, monkeypatch)

    assert [request["cmd"] for request in requests] == ["execute_python"]  # no preview asked
    assert json_text_of(result)["error"]["type"] == "NameError"
