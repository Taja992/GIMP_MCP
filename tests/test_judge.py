"""The judge step with a fake model (FunctionModel): no Ollama needed."""

import json
from typing import Any

import pytest
from fake_models import fake_verdict
from pydantic_ai import BinaryContent
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, TextPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.profiles import ModelProfile
from pydantic_ai.usage import RequestUsage

from gimp_agent.judge import (
    JUDGE_INSTRUCTIONS,
    MAX_VERDICT_TOKENS,
    OUTPUT_RETRIES,
    NoVerdictError,
    Verdict,
    judge_picture,
)
from gimp_agent.run_record import Tokens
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
    """A judge answer that passes everything except `failed` (name -> reason)."""
    return fake_verdict(failed, description=REQUEST)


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
    verdict = (await judge_picture(REQUEST, PICTURE, fake_judge(reply))).verdict
    assert verdict.failed() == {"brief": "the smile is a flat oval; the eyes are outside"}


async def test_real_fails_are_kept_as_they_are_when_differences_are_listed():
    reply = {**answer({"layout": "bottom-right"}), "differences": ["not centered"]}
    verdict = (await judge_picture(REQUEST, PICTURE, fake_judge(reply))).verdict
    assert verdict.failed() == {"layout": "bottom-right"}


async def test_all_pass_gives_no_fails():
    verdict = (await judge_picture(REQUEST, PICTURE, fake_judge(answer()))).verdict
    assert verdict.failed() == {}


async def test_fails_are_listed_with_reasons():
    reply = answer({"colors": "the circle is blue", "fit": "cut off at the right"})
    verdict = (await judge_picture(REQUEST, PICTURE, fake_judge(reply))).verdict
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

    verdict = (await judge_picture(REQUEST, PICTURE, FunctionModel(respond))).verdict
    assert verdict.failed() == {}
    assert replies == []  # both answers were used: the first was sent back


async def test_the_judgments_tokens_count_every_answer_retries_included():
    incomplete = answer()
    del incomplete["edges"]
    replies = [incomplete, answer()]

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        reply = json.dumps(replies.pop(0))
        return ModelResponse(
            parts=[TextPart(content=reply)], usage=RequestUsage(input_tokens=100, output_tokens=20)
        )

    judgment = await judge_picture(REQUEST, PICTURE, FunctionModel(respond))
    assert judgment.tokens == Tokens(input_tokens=200, output_tokens=40)  # two answers


async def test_the_answer_cap_reaches_the_model_with_thinking_on_too():
    seen: list[Any] = []
    await judge_picture(REQUEST, PICTURE, fake_judge(answer(), seen), thinking=True)

    settings = seen[0][1].model_settings or {}
    assert settings.get("max_tokens") == MAX_VERDICT_TOKENS
    assert settings.get("temperature") == 0.0


async def test_a_cut_off_answer_raises_verdict_cut_off():
    def runaway(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[], finish_reason="length")  # what a cut-off answer looks like

    with pytest.raises(NoVerdictError) as caught:
        await judge_picture(REQUEST, PICTURE, FunctionModel(runaway))

    assert str(MAX_VERDICT_TOKENS) in str(caught.value)


async def test_an_answer_that_never_fits_raises_no_verdict():
    # Not cut off, just never a Verdict: PydanticAI retries, then gives up with
    # UnexpectedModelBehavior, which must not end the whole run.
    answers: list[str] = []

    def rambling(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        answers.append("not json")
        return ModelResponse(parts=[TextPart("I think it looks fine.")])

    with pytest.raises(NoVerdictError) as caught:
        await judge_picture(REQUEST, PICTURE, FunctionModel(rambling))

    assert len(answers) == OUTPUT_RETRIES + 1  # the first answer, then every retry
    assert "no usable answer" in str(caught.value)
