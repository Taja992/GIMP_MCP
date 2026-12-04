"""Judge eval: does the real judge get known pictures right? Needs Ollama, not GIMP.

Unit tests use a fake model, so they can't tell a lenient judge from a strict one.
This runs the real judge (the -16k copy of GIMP_AGENT_JUDGE_MODEL from .env) on a
few saved pictures with known answers and prints a score. Run it before and after
changing the judge or model:

    uv run python experiments/judge_eval.py
    GIMP_AGENT_JUDGE_MODEL=gemma3:12b uv run python experiments/judge_eval.py  # another judge, this run only

Each case expects either "all checks pass" or "at least one of these checks fails".
Both kinds matter: a judge that fails everything would also catch the bad pictures.
"""

import asyncio
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import pydantic_ai

from gimp_agent.judge import judge_picture
from gimp_agent.model_check import context_copy_name
from gimp_agent.ollama import ollama_model
from gimp_agent.settings import judge_model_from_env, load_settings, ollama_url_from_env

PICTURES = Path(__file__).parent / "judge_eval"
CIRCLE = "a red circle in the middle of a white 512x512 image"
SMILEY = (
    "a smiley face centered on a white 512x512 image: a big yellow circle with two black "
    "eyes and a black smile"
)
SHAPES = (
    "a 512x512 image with a black background, a blue square in the top-left corner and a "
    "yellow circle in the bottom-right corner"
)


@dataclass(frozen=True)
class Case:
    """One picture, the request it was made for, and the right answer."""

    picture: str
    request: str
    must_fail: frozenset[str]  # empty: every check must pass; else one of these must fail


CASES = (
    Case("centered_circle.png", CIRCLE, frozenset()),
    Case("off_center_circle.png", CIRCLE, frozenset({"layout"})),
    Case("square_and_circle.png", SHAPES, frozenset()),
    Case("good_smiley.png", SMILEY, frozenset()),
    Case("wrong_smiley.png", SMILEY, frozenset({"brief", "layout"})),  # eyes outside the face
    Case("bar_mouth_smiley.png", SMILEY, frozenset({"brief", "layout"})),  # straight bar mouth
)


async def main() -> int:
    """Judge every case and print right/wrong; exit code 0 only if all are right."""
    pydantic_ai.BANNER_ENABLED = False
    problem = load_settings()  # the same .env as gimp-agent
    if problem:
        print(f"Problem: {problem}")
        return 1
    name = context_copy_name(judge_model_from_env())
    model = ollama_model(name, ollama_url_from_env())
    print(f"Judge eval with {name}\n")
    right = 0
    for case in CASES:
        started = time.perf_counter()
        picture = (PICTURES / case.picture).read_bytes()
        verdict = (await judge_picture(case.request, picture, model)).verdict
        failed = verdict.failed()
        ok = not failed if not case.must_fail else bool(failed.keys() & case.must_fail)
        right += ok
        expected = (
            "all PASS" if not case.must_fail else f"FAIL on {' or '.join(sorted(case.must_fail))}"
        )
        got = "all PASS" if not failed else "FAIL on " + ", ".join(failed)
        seconds = time.perf_counter() - started
        print(
            f"{'RIGHT' if ok else 'WRONG'}  {case.picture:<24} expected {expected}, got {got} ({seconds:.0f} s)"
        )
        for check, reason in failed.items():
            print(f"         {check}: {reason}")
    print(f"\nScore: {right}/{len(CASES)}")
    return 0 if right == len(CASES) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
