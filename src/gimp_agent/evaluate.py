"""The evaluation: run the fixed test cases through gimp-agent's loop and score each twice.

    uv run --extra agent gimp-agent --eval                      # every case
    uv run --extra agent gimp-agent --eval --case circle,crop   # some of them

Per case: make the setup (if any), run the same loop a normal gimp-agent run uses
(draw, look, judge, fix), export the final image full size, then let the
deterministic checks (eval_cases.py, pixel_checks.py) measure it. The judge's
last verdict and the checks are both kept, so the scoreboard shows where the judge
was too kind (passed a picture the checks failed) or too strict.

Needs a GIMP with the bridge running and Ollama with the models from .env. The
exported pictures land in eval_results/<date_time>/ (git-ignored).
"""

import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pydantic_ai
from pydantic_ai.mcp import MCPToolset

from gimp_agent.eval_cases import (
    SIGNATURE,
    SIGNATURE_CANVAS,
    Case,
    Evidence,
    Setup,
    pick_cases,
    source_photo,
)
from gimp_agent.gimp_client import (
    LayerListError,
    ToolFailedError,
    add_empty_layer,
    create_canvas,
    export_png,
    gimp_server,
    image_layer_names,
    open_image,
    open_image_ids,
    ping_problem,
)
from gimp_agent.loop import LayerRemovedError, Round, run_loop
from gimp_agent.model_check import Report
from gimp_agent.ollama import ModelNotReadyError, Models, ready_models
from gimp_agent.pixel_checks import CheckOutcome, load_picture
from gimp_agent.settings import ROOT, thinking_from_env
from gimp_mcp.config import max_rounds_from_env

RESULTS = ROOT / "eval_results"  # one subfolder per run (git-ignored)
SOURCE_FILE = "source_photo.png"  # the editing cases' input, saved into the run's folder


@dataclass(frozen=True)
class CaseResult:
    """One case's outcome: the loop's rounds and the deterministic checks."""

    case: Case
    request: str  # as sent, with the setup's image id filled in
    rounds: tuple[Round, ...]
    checks: tuple[CheckOutcome, ...]
    seconds: float
    stopped: str | None = None  # why the case stopped early, if it did

    @property
    def judge_passed(self) -> bool:
        """The judge's last verdict passed every check."""
        return bool(self.rounds) and not self.rounds[-1].failed

    @property
    def checks_passed(self) -> bool:
        """Every deterministic check passed."""
        return all(check.passed for check in self.checks)

    @property
    def judge_right(self) -> bool:
        """The judge said what the checks say it should have.

        It should PASS only a possible request whose checks all passed; anything else
        (a failed check, or a request that can't be done fully) should be a FAIL.
        """
        return self.judge_passed == (self.case.possible and self.checks_passed)


# ---------------------------------------------------------------- one case


async def prepare(setup: Setup, server: MCPToolset, folder: Path) -> int | None:
    """Make the case's setup in GIMP; returns the id of the image it made (None: no setup)."""
    match setup:  # like a C# switch on an enum
        case Setup.OPEN_PHOTO:
            path = folder / SOURCE_FILE
            source_photo().save(path)  # in the results folder too, so readers see the input
            return await open_image(server, path)
        case Setup.SIGNATURE:
            image_id = await create_canvas(server, SIGNATURE_CANVAS, SIGNATURE_CANVAS)
            await add_empty_layer(server, image_id, SIGNATURE)
            return image_id
        case Setup.NONE:
            return None


async def collect_evidence(
    *,
    server: MCPToolset,
    name: str,
    rounds: Sequence[Round],
    before: set[int],
    start_image: int | None,
    folder: Path,
) -> Evidence:
    """Export this case's final image (if it made one) and read the setup image's layers.

    The final image is the one the judge saw last. If it was already open before the
    case started, it belongs to an earlier case (or the user), so this case made none.
    """
    final = rounds[-1].image_id if rounds else None
    picture = None
    if final is not None and final not in before:
        path = folder / f"{name}.png"
        await export_png(server, final, path)
        picture = load_picture(path)
    start_layers: frozenset[str] = frozenset()
    if start_image is not None:
        start_layers = frozenset((await image_layer_names(server, start_image)).values())
    return Evidence(picture=picture, start_layers=start_layers)


async def run_case(
    case: Case,
    *,
    server: MCPToolset,
    models: Models,
    max_rounds: int,
    thinking: bool,
    folder: Path,
    report: Report,
) -> CaseResult:
    """Run one case: setup, the loop, the export and the checks.

    A GIMP problem (a setup or export the tool refused, a layer list GIMP didn't send)
    stops this case only: it's recorded as a failed check, and the next case runs.
    """
    started = time.perf_counter()
    before = await open_image_ids(server)
    request = case.request
    rounds: tuple[Round, ...] = ()
    stopped: str | None = None
    try:
        start_image = await prepare(case.setup, server, folder)
        request = case.request_for(start_image)
        report(f"\n== {case.name}: {request}")
        try:
            rounds = tuple(
                await run_loop(
                    request,
                    server=server,
                    model=models.drawer,
                    judge_model=models.judge,
                    max_rounds=max_rounds,
                    thinking=thinking,
                    report=report,
                )
            )
        except LayerRemovedError as error:  # a protected layer is gone: check what's left
            stopped = str(error)
        evidence = await collect_evidence(
            server=server,
            name=case.name,
            rounds=rounds,
            before=before,
            start_image=start_image,
            folder=folder,
        )
        checks = tuple(case.checks(evidence))
    except (ToolFailedError, LayerListError) as error:
        stopped = str(error)
        checks = (CheckOutcome("the case ran to the end", False, stopped),)
    seconds = time.perf_counter() - started
    result = CaseResult(case, request, rounds, checks, seconds, stopped)
    report_checks(result, report)
    return result


def report_checks(result: CaseResult, report: Report) -> None:
    """The case's deterministic checks, one line each, after the loop's own lines."""
    if result.stopped:
        report(f"  stopped: {result.stopped}")
    for check in result.checks:
        report(f"  {'PASS' if check.passed else 'FAIL'}  check: {check.name} ({check.reason})")


# ---------------------------------------------------------------- every case


async def evaluate(
    cases: Sequence[Case],
    *,
    server: MCPToolset,
    models: Models,
    max_rounds: int,
    thinking: bool,
    folder: Path,
    report: Report,
) -> list[CaseResult]:
    """Run the cases one after another in the same GIMP; one CaseResult each."""
    return [
        await run_case(
            case,
            server=server,
            models=models,
            max_rounds=max_rounds,
            thinking=thinking,
            folder=folder,
            report=report,
        )
        for case in cases
    ]


def judge_word(result: CaseResult) -> str:
    """How the judge did on this case: right, too kind or too strict."""
    if result.judge_right:
        return "right"
    return "too kind" if result.judge_passed else "too strict"


def scoreboard(results: Sequence[CaseResult]) -> str:
    """A table of every case (judge vs checks), then the totals."""
    lines = ["", f"{'case':<17}{'judge':<7}{'checks':<8}{'judge was':<11}time"]
    for result in results:
        passed = sum(check.passed for check in result.checks)
        lines.append(
            f"{result.case.name:<17}{'PASS' if result.judge_passed else 'FAIL':<7}"
            f"{f'{passed}/{len(result.checks)}':<8}{judge_word(result):<11}{result.seconds:.0f} s"
        )
    words = [judge_word(result) for result in results]
    lines += [
        "",
        f"Checks passed: {sum(result.checks_passed for result in results)}/{len(results)} cases.",
        f"Judge right: {words.count('right')}/{len(results)} "
        f"(too kind {words.count('too kind')}, too strict {words.count('too strict')}).",
    ]
    return "\n".join(lines)


def new_results_folder(root: Path) -> Path:
    """A new folder for this run, named by the date and time, e.g. 2026-12-04_153012."""
    folder = root / datetime.now().strftime("%Y-%m-%d_%H%M%S")
    folder.mkdir(parents=True)
    return folder


async def run_eval(case_names: Sequence[str] | None) -> int:
    """The whole evaluation; returns the exit code (0 = every case's checks passed)."""
    pydantic_ai.BANNER_ENABLED = False  # our own output only (PydanticAI's documented switch)
    try:
        cases = pick_cases(case_names)
        models = ready_models()
    except (ValueError, ModelNotReadyError) as error:
        print(f"Problem: {error}")
        return 1
    folder = new_results_folder(RESULTS)
    print(f"Evaluating {len(cases)} case(s); pictures go to {folder}")

    async with gimp_server() as server:
        problem = await ping_problem(server)
        if problem:
            print(f"Problem: {problem}")
            return 1
        results = await evaluate(
            cases,
            server=server,
            models=models,
            max_rounds=max_rounds_from_env(),
            thinking=thinking_from_env(),
            folder=folder,
            report=lambda line: print(line, flush=True),
        )
    print(scoreboard(results))
    return 0 if all(result.checks_passed for result in results) else 1
