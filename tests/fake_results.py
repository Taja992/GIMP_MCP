"""Hand-made evaluation results for the tests of the saved format, the report and the page."""

from pathlib import Path

from helpers import red_circle

from gimp_agent.eval_results import SavedCase, SavedRound, SavedRun, write_case, write_run
from gimp_agent.pixel_checks import CheckOutcome
from gimp_agent.run_record import CallOutcome, Tokens, ToolCall

RUN = SavedRun(
    started="2026-12-04 15:30", drawer="drawer-16k", judge="judge-16k", max_rounds=3, thinking=False
)
FAILED = {"layout": "the circle is in the corner"}


def a_round(number: int = 1, *, passed: bool = True) -> SavedRound:
    """A judged round with a picture, two tool calls (one refused) and token counts."""
    return SavedRound(
        number=number,
        note="Drew a red circle.",
        seconds=30.0,
        image_id=5,
        picture=f"demo_round{number}.png",
        description="a red circle",
        differences=[] if passed else ["not centered"],
        failed={} if passed else FAILED,
        tool_calls=[
            ToolCall("create_canvas", CallOutcome.OK),
            ToolCall("draw_shape", CallOutcome.REFUSED),
        ],
        draw_tokens=Tokens(input_tokens=5000, output_tokens=200),
        judge_tokens=Tokens(input_tokens=1000, output_tokens=100),
    )


def a_case(
    name: str = "demo",
    *,
    position: int = 1,
    judge_passed: bool = True,
    checks_passed: bool = True,
    possible: bool = True,
) -> SavedCase:
    """A finished case: one failed round, then a last round with this verdict and checks."""
    return SavedCase(
        position=position,
        name=name,
        request="a red circle in the middle",
        possible=possible,
        source_picture=None,
        final_picture=f"{name}.png",
        rounds=[a_round(1, passed=False), a_round(2, passed=judge_passed)],
        checks=[CheckOutcome("the canvas is 512 x 512", checks_passed, "the canvas is 512 x 512")],
        seconds=60.0,
        stopped=None,
    )


def write_saved_run(folder: Path, *cases: SavedCase, run: SavedRun = RUN) -> Path:
    """A run folder on disk as gimp-agent --eval leaves it: run.json, the cases, every picture."""
    folder.mkdir(parents=True, exist_ok=True)
    write_run(run, folder)
    for case in cases:
        write_case(case, folder)
        names = [round_.picture for round_ in case.rounds] + [case.final_picture]
        for name in filter(None, names):
            red_circle().save(folder / name)
    return folder
