"""Fake model answers for the agent's tests (no Ollama needed)."""

import json
from typing import Any

from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, TextPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from gimp_agent.judge import JUDGE_INSTRUCTIONS
from gimp_mcp.guidance import CHECKS

CUT_OFF = None  # FakeModel: the judge's answer is cut off this round


def fake_verdict(
    failed: dict[str, str] | None = None, description: str = "a red circle"
) -> dict[str, Any]:
    """A judge answer: every check passes, except the ones in `failed` (name -> reason).

    The shape of judge.Verdict, as the model would write it (json.dumps it to send it).
    """
    failed = failed or {}
    checks = {
        name: {"reason": failed.get(name, "looks right"), "passed": name not in failed}
        for name, _ in CHECKS
    }
    return {"description": description, "differences": [], **checks}


class FakeModel:
    """Draws by just saying so; judges with the next verdict from a list.

    One fake plays both parts: it answers as the judge when it gets the judge's
    instructions, and as the drawing model otherwise. A verdict of CUT_OFF makes the
    judge's answer run past its token cap.
    """

    def __init__(self, verdicts: list[dict[str, str] | None]) -> None:
        self.verdicts = list(verdicts)
        self.draw_prompts: list[str] = []
        self.model = FunctionModel(self.respond)

    def respond(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if info.instructions == JUDGE_INSTRUCTIONS.strip():
            verdict = self.verdicts.pop(0)
            if verdict is CUT_OFF:
                return ModelResponse(parts=[], finish_reason="length")
            return ModelResponse(parts=[TextPart(json.dumps(fake_verdict(verdict)))])
        first = messages[0]
        assert isinstance(first, ModelRequest)
        prompt = next(part for part in first.parts if isinstance(part, UserPromptPart))
        assert isinstance(prompt.content, str)
        self.draw_prompts.append(prompt.content)
        return ModelResponse(parts=[TextPart("Drew a red circle.")])
