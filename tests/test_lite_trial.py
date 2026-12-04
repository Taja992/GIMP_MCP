"""The lite trial's counting (experiments/lite_trial.py), on hand-made chat messages.

The trial itself needs Ollama and GIMP; what it reports must still be right, so the
part that reads the model's messages is tested here with fake ones.
"""

from helpers import load_experiment
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.usage import RequestUsage

from gimp_mcp.profiles import LITE_TOOLS

trial = load_experiment("lite_trial")


def response(*tools: str, input_tokens: int) -> ModelResponse:
    """The model asking for these tool calls (or answering, with no tools)."""
    parts = [ToolCallPart(tool_name=tool, args={}) for tool in tools] or [TextPart("Done.")]
    return ModelResponse(parts=parts, usage=RequestUsage(input_tokens=input_tokens))


def test_counts_calls_bad_calls_and_tokens():
    messages = [
        ModelRequest(parts=[UserPromptPart("Make a red circle.")], instructions="Drive GIMP."),
        response("create_canvas", "draw_shape", input_tokens=6200),
        ModelRequest(
            parts=[
                ToolReturnPart("create_canvas", {"ok": True, "result": {"image_id": 1}}),
                ToolReturnPart("draw_shape", "width: must be at least 1", outcome="retried"),
            ]
        ),
        response("draw_shape", input_tokens=6900),
        ModelRequest(
            parts=[ToolReturnPart("draw_shape", ["<picture>", {"ok": False, "error": {}}])]
        ),
        response("get_preview", input_tokens=6800),
        ModelRequest(parts=[ToolReturnPart("get_preview", ["<picture>", {"ok": True}])]),
        response(input_tokens=6700),  # TextPart "Done."
    ]

    calls = trial.count_calls(messages)

    assert calls.tools == ("create_canvas", "draw_shape", "draw_shape", "get_preview")
    assert calls.looks == 1
    assert calls.answer == "Done."
    assert (calls.refused, calls.failed) == (1, 1)  # schema refusal; {"ok": false}
    assert calls.model_requests == 4
    assert (calls.first_tokens, calls.peak_tokens) == (6200, 6900)
    assert calls.had_instructions


def test_a_chat_without_instructions_or_token_counts_says_so():
    messages = [ModelRequest(parts=[UserPromptPart("Hi")]), response(input_tokens=0)]

    calls = trial.count_calls(messages)

    assert not calls.had_instructions
    assert (calls.first_tokens, calls.peak_tokens) == (None, None)  # 0 = not counted


def test_a_successful_reply_with_a_picture_is_not_a_bad_call():
    reply = ToolReturnPart("draw_shape", ["<picture>", {"ok": True, "result": {}}])
    messages = [ModelRequest(parts=[reply]), response(input_tokens=5)]

    calls = trial.count_calls(messages)

    assert (calls.refused, calls.failed) == (0, 0)


def test_the_cases_only_need_lite_tools():
    # The trial compares lite with full on the same requests, so lite must be able to
    # do them all: canvas, shapes, text, open, adjust, flip.
    needed = {"create_canvas", "draw_shape", "add_text", "open_image", "adjust_colors"}
    assert needed | {"transform_layer"} <= LITE_TOOLS
    assert trial.EDIT_SOURCE.is_file()
