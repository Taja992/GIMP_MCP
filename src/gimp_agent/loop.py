"""The loop: Python forces draw -> look -> judge -> fix, and counts the rounds.

This is why gimp-agent exists. In a chat app our server can only *ask* the model to
check its work; here code takes the preview, asks the judge, and decides whether to
stop or send the failed checks back for another try.
"""

import time
from collections.abc import Collection
from dataclasses import dataclass

import pydantic_ai
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.models import Model

from gimp_agent.draw import draw
from gimp_agent.gimp_client import (
    LayerListError,
    gimp_server,
    layer_names,
    open_image_ids,
    ping_problem,
    show_result,
    take_preview,
)
from gimp_agent.judge import Verdict, VerdictCutOffError, judge_picture
from gimp_agent.model_check import Report
from gimp_agent.ollama import ModelNotReadyError, ready_models
from gimp_agent.run_record import Tokens, ToolCall
from gimp_agent.settings import thinking_from_env
from gimp_mcp.activity import append_event, new_event
from gimp_mcp.config import log_path_from_env, max_rounds_from_env
from gimp_mcp.guidance import CHECKS

NO_PICTURE = "There is no image of this run to judge: nothing was made, or it couldn't be shown."


class LayerRemovedError(Exception):
    """A layer that was there before the run is gone: stop before anything else changes.

    The drawer can't remove those layers (remove_my_layer refuses, execute_python code
    with remove_layer is refused), so this is the last safety net. GIMP has no undo a
    plug-in can call, so the user brings the layer back with Ctrl+Z.
    """


@dataclass(frozen=True)
class Round:
    """What happened in one round: the drawer's note and calls, the picture, the verdict."""

    number: int
    note: str  # the drawing model's one-line note
    verdict: Verdict | None  # None: nothing was judged (see not_judged)
    seconds: float
    image_id: int | None = None  # the image the judge looked at this round (None: no picture)
    not_judged: str = NO_PICTURE  # why there's no verdict: no picture, or a cut-off answer
    tool_calls: tuple[ToolCall, ...] = ()  # the drawer's calls this round
    draw_tokens: Tokens | None = None  # None: not counted (a hand-made Round in a test)
    judge_tokens: Tokens | None = None  # None: nothing was judged
    picture: bytes | None = None  # the PNG the judge saw (None: no picture)

    @property
    def failed(self) -> dict[str, str]:
        """Failed checks (name -> reason); empty when everything passed.

        Without a verdict the brief isn't confirmed, so the round fails on "brief".
        """
        return self.verdict.failed() if self.verdict else {"brief": self.not_judged}


def log_event(kind: str, **fields: object) -> None:
    """Add one gimp-agent line to the server's activity log (skipped when the log is off)."""
    path = log_path_from_env()
    if path is not None:  # None: GIMP_MCP_ACTIVITY_LOG=off
        append_event(path, new_event(kind, **fields))


def log_phase(phase: str, number: int, max_rounds: int) -> None:
    """Say what gimp-agent starts now ("drawing", "judging"), so a long wait doesn't look frozen."""
    log_event("agent_phase", phase=phase, round=number, max_rounds=max_rounds)


def log_round(done: Round, request: str, max_rounds: int) -> None:
    """Add the round to the activity log, so the viewers show it between tool calls."""
    log_event(
        "agent_round",
        round=done.number,
        max_rounds=max_rounds,
        request=request,
        note=done.note,
        image_id=done.image_id,
        description=done.verdict.description if done.verdict else None,
        differences=done.verdict.differences if done.verdict else None,
        passed=not done.failed,
        failed=done.failed,
        duration_ms=round(done.seconds * 1000),
    )


def image_to_judge(*, target: int | None, fixing: int | None, made: Collection[int]) -> int | None:
    """Which image the judge looks at this round; None if the run has none to show.

    Only the run's own image: the one the request is about (`target`), else the one
    being fixed since an earlier round, else the newest image the run made. Never just
    "the newest open image": that may be the user's (or an earlier eval case's), and the
    next round would then tell the drawer to edit it.

    Args:
        target: The image the request is about (e.g. a photo to edit); None: none given.
        fixing: The image judged in an earlier round of this run; None in round 1.
        made: Images open now that weren't open when the run started.
    """
    if target is not None:
        return target
    if fixing is not None:
        return fixing
    return max(made, default=None)  # GIMP numbers new images upward: the newest


async def run_loop(
    request: str,
    *,
    server: MCPToolset,
    model: Model,
    max_rounds: int,
    thinking: bool = False,
    report: Report = print,
    judge_model: Model | None = None,
    target_image: int | None = None,
) -> list[Round]:
    """Draw, look and judge until every check passes or `max_rounds` is reached.

    Args:
        request: What the user asked for.
        server: Our MCP server, already opened with `async with`.
        model: The model that draws (and judges, unless `judge_model` is given).
        max_rounds: Stop after this many rounds even if checks still fail.
        thinking: Let the model think before drawing and judging (slower).
        report: Called with each progress line.
        judge_model: A separate model for judging; None means `model` judges too.
        target_image: The image the request is about, if it was open before the run
            (the eval's photo to edit); None: only images the run makes are judged.
    """
    rounds: list[Round] = []
    fails: dict[str, str] = {}
    image_id: int | None = None  # the image to fix, from round 2 on
    protected = frozenset(await layer_names(server))  # the user's layers: never removed
    images_before = await open_image_ids(server)  # never judged unless named as the target
    own_layers: dict[int, str] = {}  # layers the drawer made (id -> name)
    for number in range(1, max_rounds + 1):
        report(f"Round {number}/{max_rounds}: drawing...")
        log_phase("drawing", number, max_rounds)
        started = time.perf_counter()
        attempt = await draw(
            request,
            fails,
            server=server,
            model=model,
            protected=protected,
            thinking=thinking,
            image_id=image_id,
            own_layers=own_layers,
        )
        report(f"  {attempt.note}")
        own_layers = await own_layers_after_drawing(server, protected)
        made = await open_image_ids(server) - images_before
        judged = image_to_judge(target=target_image, fixing=image_id, made=made)
        preview = None if judged is None else await take_preview(server, judged)
        judgment, not_judged = None, NO_PICTURE
        judged_id = None  # this round's picture only: no picture, no image judged
        if preview is not None:
            judged_id = image_id = preview.image_id
            report("  judging...")
            log_phase("judging", number, max_rounds)
            try:
                judgment = await judge_picture(request, preview.png, judge_model or model, thinking)
            except VerdictCutOffError as error:  # not fatal: the next round is judged again
                not_judged = str(error)
        seconds = time.perf_counter() - started
        done = Round(
            number,
            attempt.note,
            judgment.verdict if judgment else None,
            seconds,
            image_id=judged_id,
            not_judged=not_judged,
            tool_calls=attempt.tool_calls,
            draw_tokens=attempt.tokens,
            judge_tokens=judgment.tokens if judgment else None,
            picture=preview.png if preview else None,
        )
        rounds.append(done)
        log_round(done, request, max_rounds)
        report_verdict(done, report)
        fails = done.failed
        if not fails:
            break
    return rounds


async def own_layers_after_drawing(server: MCPToolset, protected: frozenset[int]) -> dict[int, str]:
    """The layers the drawer made so far (id -> name), after checking none of the user's is gone.

    Raises LayerRemovedError if a protected layer is missing.
    """
    layers = await layer_names(server)
    missing = sorted(protected - layers.keys())
    if missing:
        raise LayerRemovedError(
            f"layer(s) {', '.join(map(str, missing))} that were there before the run are gone. "
            "Press Ctrl+Z in GIMP to bring them back."
        )
    return {layer_id: name for layer_id, name in layers.items() if layer_id not in protected}


def report_verdict(done: Round, report: Report) -> None:
    """What the judge saw, how it differs from the request, then one line per check."""
    if done.verdict is None:
        report(f"  FAIL  brief: {done.not_judged}")
        return
    report(f"  sees: {done.verdict.description}")
    for difference in done.verdict.differences:
        report(f"  differs: {difference}")
    for name, _ in CHECKS:
        result = getattr(done.verdict, name)
        report(f"  {'PASS' if result.passed else 'FAIL'}  {name}: {result.reason}")
    report(f"  ({done.seconds:.0f} s)")


def summary(rounds: list[Round], max_rounds: int) -> str:
    """The last line: done, or what still fails after the last round."""
    last = rounds[-1]
    if not last.failed:
        return f"Done: every check passed in round {last.number} of {max_rounds}."
    still = "; ".join(f"{name} ({reason})" for name, reason in last.failed.items())
    return f"Stopped after {last.number} rounds. Still failing: {still}"


async def drive(request: str) -> int:
    """The whole gimp-agent run for one request; returns the exit code (0 = all passed)."""
    pydantic_ai.BANNER_ENABLED = False  # our own output only (PydanticAI's documented switch)
    try:
        models = ready_models()
    except ModelNotReadyError as error:
        print(f"Problem: {error}")
        return 1
    max_rounds = max_rounds_from_env()

    async with gimp_server() as server:
        problem = await ping_problem(server)
        if problem:
            print(f"Problem: {problem}")
            return 1
        before = await open_image_ids(server)  # the user's own images: never ours to show
        try:
            rounds = await run_loop(
                request,
                server=server,
                model=models.drawer,
                max_rounds=max_rounds,
                thinking=thinking_from_env(),
                report=lambda line: print(line, flush=True),
                judge_model=models.judge,
            )
        except (LayerListError, LayerRemovedError) as error:
            print(f"Stopped: {error}")
            return 1
        final = rounds[-1].image_id
        if await show_result(server, final, before):
            print(f"Opened image {final} in a GIMP window.")
    print(summary(rounds, max_rounds))
    return 0 if not rounds[-1].failed else 1
