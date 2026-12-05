"""The draw step: a fake model against our real server (child process) and the mock bridge.

This is the whole chain gimp-agent uses (agent -> MCP over stdio -> server -> bridge),
with only the model and GIMP faked.
"""

from pathlib import Path
from typing import Any

import pytest
from helpers import SNAKE_CASE_WORD, point_server_at, read_events
from mcp import Client
from mock_bridge import JsonDict, MockBridge, ok_reply, replying_to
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
    DRAW_INSTRUCTIONS,
    DRAW_TOOLS,
    MAX_ANSWER_TOKENS,
    MAX_TOOL_CALLS,
    REMOVE_LAYER_REFUSED,
    draw,
    draw_prompt,
)
from gimp_agent.gimp_client import gimp_server
from gimp_agent.run_record import CallOutcome, ToolCall

pytestmark = pytest.mark.anyio

REQUEST = "a red circle in the middle"
CODE = "image = Gimp.get_images()[0]"
NOT_YOURS = frozenset({2, 3, 4})  # the mock image's layers: there before the run
AGENT_TOOLS = {"remove_my_layer"}  # the agent's own tool, next to the server's


def tool_returns(messages: list[ModelMessage]) -> list[ToolReturnPart]:
    return [
        part
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]


async def test_model_draws_with_execute_python_and_sees_a_picture_without_checklist(
    agent_server: MCPToolset, bridge: MockBridge
):
    seen: dict[str, Any] = {}

    def fake_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if not tool_returns(messages):  # first turn: draw
            seen["tools"] = {tool.name for tool in info.function_tools}
            return ModelResponse(parts=[ToolCallPart("execute_python", {"code": CODE})])
        seen["reply"] = tool_returns(messages)[0].content
        return ModelResponse(parts=[TextPart("Drew a red circle.")])

    attempt = await draw(
        REQUEST, {}, server=agent_server, model=FunctionModel(fake_model), protected=NOT_YOURS
    )

    assert attempt.note == "Drew a red circle."
    assert attempt.tool_calls == (ToolCall("execute_python", CallOutcome.OK),)
    assert attempt.tokens.total > 0  # FunctionModel reports token counts like a real model
    assert seen["tools"] == DRAW_TOOLS | AGENT_TOOLS  # ping_gimp, get_preview etc. filtered out
    assert [r["cmd"] for r in bridge.requests] == ["execute_python", "export_preview"]
    assert bridge.requests[0]["args"]["code"] == CODE
    reply = seen["reply"]
    assert any(isinstance(part, BinaryContent) and part.is_image for part in reply)
    [info] = [part for part in reply if isinstance(part, dict)]  # PydanticAI parsed the JSON
    assert info["ok"] is True
    assert "next" not in info  # the checklist is for chat apps, not the drawing model


async def test_drawing_shows_up_in_the_activity_log(agent_server: MCPToolset, activity_log: Path):
    # The agent's server is the normal server, so every tool call the drawing model makes
    # lands in activity.jsonl, where watch_activity.py shows it live.
    calls = iter(
        [ToolCallPart("get_image_state", {}), ToolCallPart("execute_python", {"code": CODE})]
    )

    def fake_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        call = next(calls, None)
        return ModelResponse(parts=[call if call else TextPart("Done.")])

    await draw(
        REQUEST, {}, server=agent_server, model=FunctionModel(fake_model), protected=NOT_YOURS
    )

    tool_calls = [event for event in read_events(activity_log) if event["event"] == "tool_call"]
    assert [event["tool"] for event in tool_calls] == ["get_image_state", "execute_python"]
    assert all(event["ok"] for event in tool_calls)
    assert tool_calls[1]["args"]["code"] == CODE


async def test_runaway_model_is_stopped_by_the_tool_call_cap(agent_server: MCPToolset):
    def always_draw(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[ToolCallPart("execute_python", {"code": CODE})])

    attempt = await draw(
        REQUEST, {}, server=agent_server, model=FunctionModel(always_draw), protected=NOT_YOURS
    )
    assert attempt.note == f"Stopped after {MAX_TOOL_CALLS} tool calls."
    # The run ended with an exception, yet the calls it made are still reported.
    assert attempt.tool_calls
    assert {call.name for call in attempt.tool_calls} == {"execute_python"}


async def test_runaway_answer_is_cut_off_without_crashing_the_run(agent_server: MCPToolset):
    # A real round once crashed: the model wrote until the context was full.
    seen: dict[str, Any] = {}

    def runaway(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen["max_tokens"] = (info.model_settings or {}).get("max_tokens")
        return ModelResponse(parts=[], finish_reason="length")  # what a cut-off answer looks like

    attempt = await draw(
        REQUEST, {}, server=agent_server, model=FunctionModel(runaway), protected=NOT_YOURS
    )
    assert seen["max_tokens"] == MAX_ANSWER_TOKENS  # the cap reaches the model
    assert attempt.note == f"Stopped: an answer passed {MAX_ANSWER_TOKENS} tokens."


async def test_empty_answers_stop_the_attempt_without_crashing_the_run(agent_server: MCPToolset):
    # A real eval run crashed here: the model answered with nothing (no text, no tool
    # call), PydanticAI asked again, got nothing again, and raised UnexpectedModelBehavior.
    def silent(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[])

    attempt = await draw(
        REQUEST, {}, server=agent_server, model=FunctionModel(silent), protected=NOT_YOURS
    )
    assert attempt.note == "Stopped: the model gave no usable answer."
    assert attempt.tool_calls == ()


def test_first_round_prompt_is_just_the_request():
    assert draw_prompt(REQUEST, {}) == f"Make this in GIMP: {REQUEST}"


def test_later_rounds_list_the_fails():
    prompt = draw_prompt(REQUEST, {"colors": "the circle is blue", "fit": "cut off"})
    assert prompt.startswith(f"Make this in GIMP: {REQUEST}")
    assert "- colors: the circle is blue\n- fit: cut off" in prompt
    assert "Fix only these" in prompt
    assert "image_id=" not in prompt  # no image known: nothing to name


def test_later_rounds_name_the_image_to_fix():
    prompt = draw_prompt(REQUEST, {"layout": "off-center"}, image_id=7)
    assert "give image_id=7 to draw_shape and add_text. Don't make a new canvas." in prompt
    assert "Layers you made" not in prompt  # none yet


def test_later_rounds_list_only_the_models_own_layers():
    prompt = draw_prompt(REQUEST, {"layout": "mouth too high"}, 7, {12: "face", 13: "mouth"})
    assert 'Layers you made: 12 "face", 13 "mouth".' in prompt
    assert "remove_my_layer" in prompt


def calling(*calls: ToolCallPart):
    """A fake drawing model that makes these tool calls in order, then says it's done.

    Returns (model, replies): the tool replies it saw, in order.
    """
    queue = iter(calls)
    replies: list[Any] = []

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if returned := tool_returns(messages):
            replies.append(returned[-1].content)
        call = next(queue, None)
        return ModelResponse(parts=[call if call else TextPart("Done.")])

    return FunctionModel(respond), replies


async def test_remove_my_layer_removes_a_layer_the_model_made(monkeypatch: pytest.MonkeyPatch):
    async def removed(request: JsonDict) -> bytes:  # what REMOVE_CODE sets as `result`
        return ok_reply(request, {"output": "", "result": "removed"})

    model, replies = calling(ToolCallPart("remove_my_layer", {"layer_id": 12}))
    async with MockBridge(replying_to("execute_python", removed)) as bridge:
        point_server_at(monkeypatch, bridge.port)
        async with gimp_server() as server:
            await draw(REQUEST, {}, server=server, model=model, protected=NOT_YOURS)

    assert replies == [{"ok": True, "result": {"removed": 12}, "note": "Now draw that part again."}]
    code = bridge.requests[0]["args"]["code"]
    assert bridge.requests[0]["cmd"] == "execute_python"
    assert "Gimp.Layer.get_by_id(12)" in code
    assert "image.remove_layer(layer)" in code


async def test_remove_my_layer_refuses_layers_from_before_the_run(
    agent_server: MCPToolset, bridge: MockBridge
):
    model, replies = calling(ToolCallPart("remove_my_layer", {"layer_id": 2}))

    attempt = await draw(REQUEST, {}, server=agent_server, model=model, protected=NOT_YOURS)

    assert replies[0]["ok"] is False
    assert replies[0]["error"]["type"] == "Refused"
    assert "Layer 2 was there before you started" in replies[0]["error"]["message"]
    assert bridge.requests == []  # nothing reached GIMP
    # in the server's error shape, so the record counts it as failed, not ok
    assert attempt.tool_calls == (ToolCall("remove_my_layer", CallOutcome.FAILED),)


async def test_remove_my_layer_says_when_the_layer_is_missing(monkeypatch: pytest.MonkeyPatch):
    async def missing(request: JsonDict) -> bytes:  # what REMOVE_CODE sets for an unknown id
        return ok_reply(request, {"output": "", "result": "missing"})

    model, replies = calling(ToolCallPart("remove_my_layer", {"layer_id": 99}))
    async with MockBridge(replying_to("execute_python", missing)) as bridge:
        point_server_at(monkeypatch, bridge.port)
        async with gimp_server() as server:
            await draw(REQUEST, {}, server=server, model=model, protected=NOT_YOURS)

    assert replies[0]["ok"] is False
    assert replies[0]["error"]["type"] == "LayerNotFound"


async def test_execute_python_that_removes_layers_is_refused(
    agent_server: MCPToolset, bridge: MockBridge
):
    code = "image = Gimp.get_images()[0]; image.remove_layer(image.get_layers()[0])"
    model, replies = calling(ToolCallPart("execute_python", {"code": code}))

    await draw(REQUEST, {}, server=agent_server, model=model, protected=NOT_YOURS)

    assert replies == [REMOVE_LAYER_REFUSED]
    assert bridge.requests == []  # nothing reached GIMP


async def test_instructions_explain_exactly_the_drawers_tools(mcp_client: Client):
    """Guard: the instructions mustn't name a tool the drawer doesn't have, or skip one."""
    tools = (await mcp_client.list_tools()).tools
    server_tools = {tool.name for tool in tools}
    properties = [prop for tool in tools for prop in tool.input_schema["properties"].items()]
    parameters = {name for name, _ in properties}
    choices = {value for _, prop in properties for value in prop.get("enum", [])}  # "curve"
    offered = DRAW_TOOLS | AGENT_TOOLS
    words = set(SNAKE_CASE_WORD.findall(DRAW_INSTRUCTIONS))

    assert offered <= words  # every tool it has is explained
    assert words & server_tools <= DRAW_TOOLS  # no server tool it can't call
    assert words <= server_tools | parameters | choices | offered  # nothing made up
