"""The judge step with a fake model (FunctionModel): no Ollama needed."""

import json
import subprocess
import sys
from typing import Any

import pytest
from pydantic_ai import BinaryContent
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, TextPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.profiles import ModelProfile

from gimp_agent.judge import JUDGE_INSTRUCTIONS, Verdict, judge_picture
from gimp_mcp.guidance import CHECKS

pytestmark = pytest.mark.anyio

REQUEST = "a red circle in the middle"
PICTURE = b"\x89PNG fake picture bytes"
# FunctionModel's default profile plus thinking support. Without it PydanticAI drops the
# thinking setting before the fake sees it, as it does for any model that can't think.
CAN_THINK = ModelProfile(
    supports_json_schema_output=True, supports_json_object_output=True, supports_thinking=True
)


def answer(failed: dict[str, str] | None = None) -> dict[str, Any]:
    """A judge answer: every check passes, except the ones in `failed` (name -> reason)."""
    failed = failed or {}
    checks = {
        name: {"reason": failed.get(name, "looks right"), "passed": name not in failed}
        for name, _ in CHECKS
    }
    return {"description": "a red circle in the middle", "differences": [], **checks}


def fake_judge(reply: dict[str, Any], seen: list[Any] | None = None) -> FunctionModel:
    """A fake model that always gives `reply`, and records what it was sent in `seen`."""

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if seen is not None:
            seen.append((messages, info))
        return ModelResponse(parts=[TextPart(content=json.dumps(reply))])

    return FunctionModel(respond, profile=CAN_THINK)


def test_verdict_fields_match_the_checks():
    # Verdict is written by hand; this catches a check added to or renamed in guidance.py.
    checks = [name for name, _ in CHECKS]
    assert list(Verdict.model_fields) == ["description", "differences", *checks]


async def test_listed_differences_overrule_an_all_pass():
    # The 8B judge described a wrong smiley correctly and still passed every check:
    # code counts any listed difference as a failed brief.
    reply = {**answer(), "differences": ["the smile is a flat oval", "the eyes are outside"]}
    verdict = await judge_picture(REQUEST, PICTURE, fake_judge(reply))
    assert verdict.failed() == {"brief": "the smile is a flat oval; the eyes are outside"}


async def test_real_fails_are_kept_as_they_are_when_differences_are_listed():
    reply = {**answer({"layout": "bottom-right"}), "differences": ["not centered"]}
    verdict = await judge_picture(REQUEST, PICTURE, fake_judge(reply))
    assert verdict.failed() == {"layout": "bottom-right"}


async def test_all_pass_gives_no_fails():
    verdict = await judge_picture(REQUEST, PICTURE, fake_judge(answer()))
    assert verdict.failed() == {}


async def test_fails_are_listed_with_reasons():
    reply = answer({"colors": "the circle is blue", "fit": "cut off at the right"})
    verdict = await judge_picture(REQUEST, PICTURE, fake_judge(reply))
    assert verdict.failed() == {"colors": "the circle is blue", "fit": "cut off at the right"}


async def test_model_gets_request_picture_instructions_and_temperature_zero():
    seen: list[Any] = []
    await judge_picture(REQUEST, PICTURE, fake_judge(answer(), seen))

    messages, info = seen[0]
    request = messages[0]
    assert isinstance(request, ModelRequest)
    prompt = next(part for part in request.parts if isinstance(part, UserPromptPart))
    text, picture = prompt.content
    assert isinstance(text, str)
    assert REQUEST in text
    assert isinstance(picture, BinaryContent)
    assert picture.data == PICTURE
    assert picture.media_type == "image/png"
    assert info.instructions == JUDGE_INSTRUCTIONS.strip()  # PydanticAI trims the ends
    assert (info.model_settings or {}).get("temperature") == 0.0
    # PydanticAI moves the thinking setting into the request parameters.
    assert info.model_request_parameters.thinking is False  # off unless asked for


async def test_thinking_can_be_turned_on_and_keeps_temperature_zero():
    seen: list[Any] = []
    await judge_picture(REQUEST, PICTURE, fake_judge(answer(), seen), thinking=True)
    info = seen[0][1]
    assert info.model_request_parameters.thinking is True
    assert (info.model_settings or {}).get("temperature") == 0.0


async def test_answer_missing_a_check_is_retried():
    incomplete = answer()
    del incomplete["edges"]
    replies = [incomplete, answer()]  # wrong first, right after the retry

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[TextPart(content=json.dumps(replies.pop(0)))])

    verdict = await judge_picture(REQUEST, PICTURE, FunctionModel(respond))
    assert verdict.failed() == {}
    assert replies == []  # both answers were used: the first was sent back


def test_command_does_not_import_the_extra_packages():
    # cli.py must start without the `agent` extra (PydanticAI, python-dotenv), so it can
    # tell users to add --extra agent. It imports settings.py, so that must not import
    # dotenv at the top either. A fresh Python process: this one has imported both.
    code = "import sys, gimp_agent.cli; print(sorted({'pydantic_ai', 'dotenv'} & set(sys.modules)))"
    output = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout
    assert output.strip() == "[]"
