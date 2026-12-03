"""The draw step: a fake model against our real server (child process) and the mock bridge.

This is the whole chain gimp-agent uses (agent -> MCP over stdio -> server -> bridge),
with only the model and GIMP faked.
"""

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from mock_bridge import MockBridge
from pydantic_ai import BinaryContent
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel

from gimp_agent.draw import (
    DRAW_TOOLS,
    MAX_ANSWER_TOKENS,
    MAX_TOOL_CALLS,
    draw,
    draw_prompt,
    drop_next,
    gimp_server,
)

pytestmark = pytest.mark.anyio

REQUEST = "a red circle in the middle"
CODE = "image = Gimp.get_images()[0]"


@pytest.fixture
async def server(bridge: MockBridge, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MCPToolset]:
    """Our real server as a child process, talking to the mock bridge."""
    monkeypatch.setenv("GIMP_MCP_PORT", str(bridge.port))  # the child gets a copy of os.environ
    async with gimp_server() as toolset:
        yield toolset


def tool_returns(messages: list[ModelMessage]) -> list[ToolReturnPart]:
    return [
        part
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]


async def test_model_draws_with_execute_python_and_sees_a_picture_without_checklist(
    server: MCPToolset, bridge: MockBridge
):
    seen: dict[str, Any] = {}

    def fake_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if not tool_returns(messages):  # first turn: draw
            seen["tools"] = {tool.name for tool in info.function_tools}
            return ModelResponse(parts=[ToolCallPart("execute_python", {"code": CODE})])
        seen["reply"] = tool_returns(messages)[0].content
        return ModelResponse(parts=[TextPart("Drew a red circle.")])

    note = await draw(REQUEST, {}, server, FunctionModel(fake_model))

    assert note == "Drew a red circle."
    assert seen["tools"] == DRAW_TOOLS  # ping_gimp and get_preview are filtered out
    assert [r["cmd"] for r in bridge.requests] == ["execute_python", "export_preview"]
    assert bridge.requests[0]["args"]["code"] == CODE
    reply = seen["reply"]
    assert any(isinstance(part, BinaryContent) and part.is_image for part in reply)
    [info] = [part for part in reply if isinstance(part, dict)]  # PydanticAI parsed the JSON
    assert info["ok"] is True
    assert "next" not in info  # the checklist is for chat apps, not the drawing model


async def test_drawing_shows_up_in_the_activity_log(server: MCPToolset, activity_log: Path):
    # The agent's server is the normal server, so every tool call the drawing model makes
    # lands in activity.jsonl, where watch_activity.py shows it live.
    calls = iter(
        [ToolCallPart("get_image_state", {}), ToolCallPart("execute_python", {"code": CODE})]
    )

    def fake_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        call = next(calls, None)
        return ModelResponse(parts=[call if call else TextPart("Done.")])

    await draw(REQUEST, {}, server, FunctionModel(fake_model))

    events = [json.loads(line) for line in activity_log.read_text(encoding="utf-8").splitlines()]
    tool_calls = [event for event in events if event["event"] == "tool_call"]
    assert [event["tool"] for event in tool_calls] == ["get_image_state", "execute_python"]
    assert all(event["ok"] for event in tool_calls)
    assert tool_calls[1]["args"]["code"] == CODE


async def test_agents_server_always_allows_python(
    bridge: MockBridge, monkeypatch: pytest.MonkeyPatch
):
    # The agent draws with execute_python, so a terminal "off" mustn't reach its server.
    monkeypatch.setenv("GIMP_MCP_PORT", str(bridge.port))
    monkeypatch.setenv("GIMP_MCP_ALLOW_PYTHON", "0")
    async with gimp_server() as server:
        await server.client.call_tool("execute_python", {"code": CODE}, raise_on_error=False)
    assert bridge.requests[0]["cmd"] == "execute_python"  # reached GIMP


async def test_runaway_model_is_stopped_by_the_tool_call_cap(server: MCPToolset):
    def always_draw(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[ToolCallPart("execute_python", {"code": CODE})])

    note = await draw(REQUEST, {}, server, FunctionModel(always_draw))
    assert note == f"Stopped after {MAX_TOOL_CALLS} tool calls."


async def test_runaway_answer_is_cut_off_without_crashing_the_run(server: MCPToolset):
    # A real round once crashed: the model wrote until the context was full.
    seen: dict[str, Any] = {}

    def runaway(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen["max_tokens"] = (info.model_settings or {}).get("max_tokens")
        return ModelResponse(parts=[], finish_reason="length")  # what a cut-off answer looks like

    note = await draw(REQUEST, {}, server, FunctionModel(runaway))
    assert seen["max_tokens"] == MAX_ANSWER_TOKENS  # the cap reaches the model
    assert note == f"Stopped: an answer passed {MAX_ANSWER_TOKENS} tokens."


def test_first_round_prompt_is_just_the_request():
    assert draw_prompt(REQUEST, {}) == f"Make this in GIMP: {REQUEST}"


def test_later_rounds_list_the_fails():
    prompt = draw_prompt(REQUEST, {"colors": "the circle is blue", "fit": "cut off"})
    assert prompt.startswith(f"Make this in GIMP: {REQUEST}")
    assert "- colors: the circle is blue\n- fit: cut off" in prompt
    assert "Fix only these" in prompt
    assert "Gimp.Image.get_by_id" not in prompt  # no image known: nothing to name


def test_later_rounds_name_the_image_to_fix():
    prompt = draw_prompt(REQUEST, {"layout": "off-center"}, image_id=7)
    assert "Work on image 7; don't make a new image:" in prompt
    assert "image = Gimp.Image.get_by_id(7)" in prompt
    # A real round failed with NameError: the model knew the image but not its layer.
    assert "layer = image.get_layers()[0]" in prompt
    assert "If image.is_valid() is False" in prompt  # get_by_id trap: closed ids still "work"


def test_drop_next_leaves_other_parts_alone():
    picture = BinaryContent(data=b"png", media_type="image/png")
    result = drop_next([picture, {"ok": True, "next": "check it"}, "plain text"])
    assert result == [picture, {"ok": True}, "plain text"]
