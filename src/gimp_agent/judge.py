"""The judge step: the model looks at a picture and answers PASS/FAIL for each check.

The model only judges; Python decides what happens next (stop, or fix the fails).
The checks come from guidance.CHECKS, the same list chat apps get as a checklist,
so both ways of looping check the same things.
"""

from pydantic import BaseModel, Field
from pydantic_ai import Agent, BinaryContent, NativeOutput
from pydantic_ai.models import Model
from pydantic_ai.settings import ModelSettings

from gimp_mcp.guidance import CHECKS

MEANINGS = dict(CHECKS)  # check name -> what it means; a renamed check fails at import
OUTPUT_RETRIES = 3  # how often the model may retry an answer that doesn't fit Verdict


class CheckResult(BaseModel):
    """One check: what the model sees, then PASS or FAIL."""

    # reason comes first: the model writes what it sees before deciding, which gives
    # better verdicts than deciding first and explaining afterwards.
    reason: str = Field(description="One short sentence: what you see for this check.")
    passed: bool = Field(description="true = PASS, false = FAIL.")


class Verdict(BaseModel):
    """The judge's answer: one field per check, so the model can't skip one.

    Field names must match guidance.CHECKS in order (test_judge.py checks this).
    """

    brief: CheckResult = Field(description=MEANINGS["brief"])
    layout: CheckResult = Field(description=MEANINGS["layout"])
    colors: CheckResult = Field(description=MEANINGS["colors"])
    edges: CheckResult = Field(description=MEANINGS["edges"])
    fit: CheckResult = Field(description=MEANINGS["fit"])

    def failed(self) -> dict[str, str]:
        """The failed checks: name -> reason. Empty if everything passed."""
        results = {name: getattr(self, name) for name, _ in CHECKS}
        return {name: result.reason for name, result in results.items() if not result.passed}


def _checks_list() -> str:
    """The checks as lines: "- brief: everything asked for is there, nothing extra"."""
    return "\n".join(f"- {name}: {meaning}" for name, meaning in CHECKS)


JUDGE_INSTRUCTIONS = f"""\
You check a picture made in GIMP against the user's request. Judge only what you see.

For each check, first write a short reason describing what you see, then passed:
true (PASS) or false (FAIL).
{_checks_list()}

Fail a check if something asked for is missing or wrong. Don't fail a check over
details the request didn't mention.
"""

judge_agent = Agent(
    output_type=NativeOutput(Verdict),  # Ollama is forced to write JSON in this shape
    instructions=JUDGE_INSTRUCTIONS,
    retries=OUTPUT_RETRIES,
    model_settings=ModelSettings(temperature=0.0),  # same picture, same verdict
)


async def judge_picture(
    request: str, picture: bytes, model: Model, thinking: bool = False
) -> Verdict:
    """Ask the model to judge a picture against the user's request.

    Args:
        request: What the user asked for, e.g. "a red circle in the middle".
        picture: The preview as PNG bytes.
        model: The model to ask (Ollama for real, a fake in tests).
        thinking: Let the model think before answering (GIMP_AGENT_THINKING). Off by
            default: same verdicts in our test, several times faster.
    """
    prompt = [
        f"The user's request: {request}",
        BinaryContent(data=picture, media_type="image/png"),
    ]
    # Added on top of the agent's own settings, so temperature 0 stays.
    result = await judge_agent.run(
        prompt, model=model, model_settings=ModelSettings(thinking=thinking)
    )
    return result.output
