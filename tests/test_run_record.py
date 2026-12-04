"""run_record: tool calls and tokens read from hand-made PydanticAI messages."""

from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.usage import RequestUsage

from gimp_agent.run_record import CallOutcome, Tokens, ToolCall, tokens_used, tool_calls

MESSAGES = [
    ModelResponse(
        parts=[ToolCallPart("create_canvas", {}), ToolCallPart("draw_shape", {})],
        usage=RequestUsage(input_tokens=1000, output_tokens=50),
    ),
    ModelRequest(
        parts=[
            ToolReturnPart("create_canvas", {"ok": True, "result": {"image_id": 1}}),
            ToolReturnPart("draw_shape", "width: must be at least 1", outcome="retried"),
        ]
    ),
    ModelResponse(
        parts=[ToolCallPart("draw_shape", {})],
        usage=RequestUsage(input_tokens=1200, output_tokens=40),
    ),
    ModelRequest(parts=[ToolReturnPart("draw_shape", ["<picture>", {"ok": False, "error": {}}])]),
    ModelResponse(
        parts=[TextPart("Done.")], usage=RequestUsage(input_tokens=1300, output_tokens=5)
    ),
]


def test_tool_calls_are_read_from_the_replies_in_order():
    assert tool_calls(MESSAGES) == (
        ToolCall("create_canvas", CallOutcome.OK),
        ToolCall("draw_shape", CallOutcome.REFUSED),  # bad arguments: never reached our tool
        ToolCall("draw_shape", CallOutcome.FAILED),  # our tool said "ok": false, next to a picture
    )


def test_a_call_without_a_reply_is_left_out():
    # A run stopped by a limit asks for a call that never runs.
    assert tool_calls([ModelResponse(parts=[ToolCallPart("draw_shape", {})])]) == ()


def test_tokens_add_up_every_answer():
    tokens = tokens_used(MESSAGES)
    assert tokens == Tokens(input_tokens=3500, output_tokens=95)
    assert tokens.total == 3595
