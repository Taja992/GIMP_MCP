"""The judge step: the model looks at a picture and answers PASS/FAIL for each check.

The model only judges; Python decides what happens next (stop, or fix the fails).
The checks come from guidance.CHECKS, the same list chat apps get as a checklist,
so both ways of looping check the same things.
"""

from dataclasses import dataclass

from pydantic import BaseModel, Field
from pydantic_ai import (
    Agent,
    BinaryContent,
    NativeOutput,
    OutputTokenLimitExceeded,
    UnexpectedModelBehavior,
)
from pydantic_ai.models import Model
from pydantic_ai.settings import ModelSettings

from gimp_agent.run_record import Tokens, tokens_used
from gimp_mcp.guidance import CHECKS

MEANINGS = dict(CHECKS)  # check name -> what it means; a renamed check fails at import
OUTPUT_RETRIES = 3  # how often the model may retry an answer that doesn't fit Verdict
# Per answer, like the drawer's cap: a verdict is a few hundred tokens, so a longer one
# is a runaway that would otherwise fill the context and crash the run.
MAX_VERDICT_TOKENS = 2000


class NoVerdictError(Exception):
    """The judge gave no usable verdict: its answer was cut off, or never fit Verdict."""


class CheckResult(BaseModel):
    """One check: what the model sees, then PASS or FAIL."""

    # reason comes first: the model writes what it sees before deciding, which gives
    # better verdicts than deciding first and explaining afterwards.
    reason: str = Field(description="One short sentence: what you see for this check.")
    passed: bool = Field(description="true = PASS, false = FAIL.")


class Verdict(BaseModel):
    """The judge's answer: what it sees, how that differs from the request, then the checks.

    The 8B judge described a wrong smiley correctly (eyes above the face, a flat oval
    for a mouth) and still passed every check. So it now lists the differences too,
    and code decides: listed differences count as a FAIL even if every check says PASS
    (see failed()). Same idea as Research Agent: the LLM reports, code checks.
    One field per check, so the model can't skip one. Fields must be description,
    differences, then guidance.CHECKS in order (test_judge.py checks this).
    """

    description: str = Field(
        description="Every part you see: shape, color, size, where it is on the canvas, "
        "and where it sits relative to the other parts."
    )
    differences: list[str] = Field(
        description="Every way the picture differs from the request: missing parts, parts in "
        "the wrong place or outside what they belong to, wrong shape, wrong color. "
        "Empty list if it matches."
    )
    brief: CheckResult = Field(description=MEANINGS["brief"])
    layout: CheckResult = Field(description=MEANINGS["layout"])
    colors: CheckResult = Field(description=MEANINGS["colors"])
    edges: CheckResult = Field(description=MEANINGS["edges"])
    fit: CheckResult = Field(description=MEANINGS["fit"])

    def failed(self) -> dict[str, str]:
        """The failed checks: name -> reason. Empty if everything passed.

        If every check passed but the judge listed differences, code overrules it:
        that counts as a failed brief, with the differences as the reason.
        """
        results = {name: getattr(self, name) for name, _ in CHECKS}
        failed = {name: result.reason for name, result in results.items() if not result.passed}
        if not failed and self.differences:
            failed = {"brief": "; ".join(self.differences)}
        return failed


def _checks_list() -> str:
    """The checks as lines: "- brief: everything asked for is there, nothing extra"."""
    return "\n".join(f"- {name}: {meaning}" for name, meaning in CHECKS)


JUDGE_INSTRUCTIONS = f"""\
You check a picture made in GIMP against the user's request. Judge only what you see.

First, in description, describe the picture: every shape or part you see, its color,
size and place on the canvas, and where it sits relative to the other parts (inside,
outside, above, below, overlapping). Describe what is really there, not what was asked.

Then, in differences, list every way the picture differs from the request (an empty
list if it matches).

Then, for each check, write a short reason and passed: true (PASS) or false (FAIL).
{_checks_list()}

Compare your description with the request, part by part:
- Every part the request names must be there, with the right shape and color.
- Parts of one thing belong inside or attached to it, the way the request means
  (for example, the features of a face are inside the face).
- A part that is missing, in the wrong place, outside what it belongs to, or the wrong
  shape fails brief or layout.
Don't fail a check over details the request didn't mention.
"""

judge_agent = Agent(
    output_type=NativeOutput(Verdict),  # Ollama is forced to write JSON in this shape
    instructions=JUDGE_INSTRUCTIONS,
    retries=OUTPUT_RETRIES,
    model_settings=ModelSettings(temperature=0.0, max_tokens=MAX_VERDICT_TOKENS),  # 0: same verdict
)


@dataclass(frozen=True)
class Judgment:
    """The judge's verdict, and the tokens it took (retries included)."""

    verdict: Verdict
    tokens: Tokens


async def judge_picture(
    request: str, picture: bytes, model: Model, thinking: bool = False
) -> Judgment:
    """Ask the model to judge a picture against the user's request.

    Args:
        request: What the user asked for, e.g. "a red circle in the middle".
        picture: The preview as PNG bytes.
        model: The model to ask (Ollama for real, a fake in tests).
        thinking: Let the model think before answering (GIMP_AGENT_THINKING). Off by
            default: same verdicts in our test, several times faster.

    Raises:
        NoVerdictError: The answer ran past MAX_VERDICT_TOKENS, or still didn't fit
            Verdict after OUTPUT_RETRIES retries (empty, broken JSON).
    """
    prompt = [
        f"The user's request: {request}",
        BinaryContent(data=picture, media_type="image/png"),
    ]
    # Added on top of the agent's own settings, so temperature 0 and the cap stay.
    try:
        result = await judge_agent.run(
            prompt, model=model, model_settings=ModelSettings(thinking=thinking)
        )
    # OutputTokenLimitExceeded is a kind of UnexpectedModelBehavior, so it comes first.
    except OutputTokenLimitExceeded as error:
        raise NoVerdictError(
            f"The judge's answer passed {MAX_VERDICT_TOKENS} tokens and was cut off, "
            "so nobody checked this picture."
        ) from error
    except UnexpectedModelBehavior as error:
        raise NoVerdictError(
            f"The judge gave no usable answer, even after {OUTPUT_RETRIES} retries, "
            "so nobody checked this picture."
        ) from error
    return Judgment(result.output, tokens_used(result.all_messages()))
