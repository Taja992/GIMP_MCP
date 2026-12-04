"""The evaluation: run the fixed test cases through gimp-agent's loop and score each twice.

    uv run --extra agent gimp-agent --eval                      # every case
    uv run --extra agent gimp-agent --eval --case circle,crop   # some of them

Per case: make the setup (if any), run the same loop a normal gimp-agent run uses
(draw, look, judge, fix), export the final image full size, then let the
deterministic checks (eval_cases.py, pixel_checks.py) measure it. The judge's
last verdict and the checks are both kept, so the scoreboard shows where the judge
was too kind (passed a picture the checks failed) or too strict.

Each case is saved as soon as it finishes (eval_results.py), so a crash later keeps
the cases before it; use_cases.md is written from the saved files at the end
(eval_report.py). Needs a GIMP with the bridge running and Ollama with the models
from .env. Results land in eval_results/<date_time>/ (git-ignored).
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
from gimp_agent.eval_report import scoreboard, write_use_cases
from gimp_agent.eval_results import (
    SOURCE_FILE,
    SavedCase,
    SavedRun,
    final_picture_name,
    saved_round,
    write_case,
    write_run,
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


@dataclass(frozen=True)
class EvalRun:
    """What every case of one run shares (a parameter object: one argument, not six)."""

    server: MCPToolset
    models: Models
    max_rounds: int
    thinking: bool
    folder: Path  # this run's results folder
    report: Report  # where progress lines go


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
        path = folder / final_picture_name(name)
        await export_png(server, final, path)
        picture = load_picture(path)
    start_layers: frozenset[str] = frozenset()
    if start_image is not None:
        start_layers = frozenset((await image_layer_names(server, start_image)).values())
    return Evidence(picture=picture, start_layers=start_layers)


async def run_case(case: Case, position: int, run: EvalRun) -> SavedCase:
    """Run one case (setup, the loop, the export, the checks) and save it.

    A GIMP problem (a setup or export the tool refused, a layer list GIMP didn't send)
    stops this case only: it's recorded as a failed check, and the next case runs.
    """
    started = time.perf_counter()
    before = await open_image_ids(run.server)
    request = case.request
    rounds: tuple[Round, ...] = ()
    stopped: str | None = None
    made_picture = False
    try:
        start_image = await prepare(case.setup, run.server, run.folder)
        request = case.request_for(start_image)
        run.report(f"\n== {case.name}: {request}")
        try:
            rounds = tuple(
                await run_loop(
                    request,
                    server=run.server,
                    model=run.models.drawer,
                    judge_model=run.models.judge,
                    max_rounds=run.max_rounds,
                    thinking=run.thinking,
                    report=run.report,
                    target_image=start_image,
                )
            )
        except LayerRemovedError as error:  # a protected layer is gone: check what's left
            stopped = str(error)
        evidence = await collect_evidence(
            server=run.server,
            name=case.name,
            rounds=rounds,
            before=before,
            start_image=start_image,
            folder=run.folder,
        )
        made_picture = evidence.picture is not None
        checks = case.checks(evidence)
    except (ToolFailedError, LayerListError) as error:
        stopped = str(error)
        checks = [CheckOutcome("the case ran to the end", False, stopped)]
    saved = SavedCase(
        position=position,
        name=case.name,
        request=request,
        possible=case.possible,
        source_picture=SOURCE_FILE if case.setup is Setup.OPEN_PHOTO else None,
        final_picture=final_picture_name(case.name) if made_picture else None,
        rounds=[saved_round(done, case.name, run.folder) for done in rounds],
        checks=checks,
        seconds=time.perf_counter() - started,
        stopped=stopped,
    )
    write_case(saved, run.folder)
    report_checks(saved, run.report)
    return saved


def report_checks(case: SavedCase, report: Report) -> None:
    """The case's deterministic checks, one line each, after the loop's own lines."""
    if case.stopped:
        report(f"  stopped: {case.stopped}")
    for check in case.checks:
        report(f"  {'PASS' if check.passed else 'FAIL'}  check: {check.name} ({check.reason})")


# ---------------------------------------------------------------- every case


async def evaluate(cases: Sequence[Case], run: EvalRun) -> list[SavedCase]:
    """Run the cases one after another in the same GIMP; one saved case each."""
    return [await run_case(case, position, run) for position, case in enumerate(cases, start=1)]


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
    max_rounds, thinking = max_rounds_from_env(), thinking_from_env()
    started = datetime.now().strftime("%Y-%m-%d %H:%M")
    drawer, judge = models.drawer.model_name, models.judge.model_name
    write_run(
        SavedRun(
            started=started, drawer=drawer, judge=judge, max_rounds=max_rounds, thinking=thinking
        ),
        folder,
    )
    print(f"Evaluating {len(cases)} case(s); results go to {folder}")

    async with gimp_server() as server:
        problem = await ping_problem(server)
        if problem:
            print(f"Problem: {problem}")
            return 1
        run = EvalRun(
            server, models, max_rounds, thinking, folder, lambda line: print(line, flush=True)
        )
        saved = await evaluate(cases, run)
    print(scoreboard(saved))
    print(f"\nUse-case file: {write_use_cases(folder)}")
    return 0 if all(case.checks_passed for case in saved) else 1
