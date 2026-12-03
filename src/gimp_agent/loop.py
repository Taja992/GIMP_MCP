"""The loop: Python forces draw -> look -> judge -> fix, and counts the rounds.

This is why gimp-agent exists. In a chat app our server can only *ask* the model to
check its work; here code takes the preview, asks the judge, and decides whether to
stop or send the failed checks back for another try.
"""

import base64
import json
import os
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pydantic_ai
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.models import Model

from gimp_agent.draw import draw, gimp_server
from gimp_agent.judge import Verdict, judge_picture
from gimp_agent.model_check import (
    check_model,
    context_copy_name,
    judge_model_from_env,
    model_from_env,
    models_from_env,
    ollama_url_from_env,
    thinking_from_env,
)
from gimp_agent.ollama import ollama_model
from gimp_agent.setup import Report
from gimp_mcp.activity import SCHEMA_VERSION, append_event, log_path_from_env
from gimp_mcp.guidance import CHECKS, max_rounds_from_env

NO_PICTURE = "No image is open, so nothing was drawn."


@dataclass(frozen=True)
class Round:
    """What happened in one round: the drawer's note and the judge's verdict."""

    number: int
    note: str  # the drawing model's one-line note
    verdict: Verdict | None  # None: there was no picture to judge
    seconds: float
    image_id: int | None = None  # the image the judge looked at

    @property
    def failed(self) -> dict[str, str]:
        """Failed checks (name -> reason); empty when everything passed."""
        return self.verdict.failed() if self.verdict else {"brief": NO_PICTURE}


async def call_json(server: MCPToolset, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    """Call one of our server's tools directly (code, not the model) and read its JSON."""
    result = await server.client.call_tool(tool, args, raise_on_error=False)
    for block in result.content:
        if block.type == "text":
            return json.loads(block.text)
    return {}


async def take_preview(server: MCPToolset) -> tuple[bytes, int] | None:
    """The newest image as (PNG bytes, image id), via get_preview; None if nothing to show."""
    result = await server.client.call_tool("get_preview", {}, raise_on_error=False)
    picture = next(
        (base64.b64decode(block.data) for block in result.content if block.type == "image"), None
    )
    info = next((json.loads(block.text) for block in result.content if block.type == "text"), {})
    if picture is None or not info.get("ok"):
        return None
    return picture, info["result"]["image_id"]


async def open_image_ids(server: MCPToolset) -> set[int]:
    """Ids of the images open right now (empty if none), from get_image_state."""
    state = await call_json(server, "get_image_state", {})
    return {image["image_id"] for image in state.get("result", {}).get("open_images", [])}


SHOW_CODE = """\
image = Gimp.Image.get_by_id({image_id})
if not image.is_valid():  # get_by_id gives an object even for a closed image
    result = "closed"
else:
    try:
        Gimp.Display.new(image)
        result = "opened"
    except TypeError:  # GIMP without a screen (headless) can't open windows
        result = "no screen"
"""


async def show_result(server: MCPToolset, image_id: int | None, before: set[int]) -> bool:
    """Open a GIMP window for the final image if this run created it; True if one opened.

    GIMP can't tell us whether an image has a window, but it can't have one if the
    model made it during this run (the draw instructions never open one). Images that
    were open before the run already have their window.
    """
    if image_id is None or image_id in before:
        return False
    reply = await call_json(server, "execute_python", {"code": SHOW_CODE.format(image_id=image_id)})
    return reply.get("result", {}).get("result") == "opened"


def log_round(done: Round, request: str, max_rounds: int) -> None:
    """Add the round to the activity log, so watch_activity.py shows it between tool calls."""
    path = log_path_from_env()
    if path is None:  # GIMP_MCP_ACTIVITY_LOG=off
        return
    append_event(
        path,
        {
            "schema": SCHEMA_VERSION,
            "time": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "event": "agent_round",
            "round": done.number,
            "max_rounds": max_rounds,
            "request": request,
            "note": done.note,
            "image_id": done.image_id,
            "description": done.verdict.description if done.verdict else None,
            "passed": not done.failed,
            "failed": done.failed,
            "duration_ms": round(done.seconds * 1000),
            "pid": os.getpid(),
        },
    )


async def run_loop(
    request: str,
    server: MCPToolset,
    model: Model,
    max_rounds: int,
    thinking: bool = False,
    report: Report = print,
    judge_model: Model | None = None,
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
    """
    rounds: list[Round] = []
    fails: dict[str, str] = {}
    image_id: int | None = None  # the image to fix, from round 2 on
    for number in range(1, max_rounds + 1):
        report(f"Round {number}/{max_rounds}: drawing...")
        started = time.perf_counter()
        note = await draw(request, fails, server, model, thinking, image_id)
        report(f"  {note}")
        preview = await take_preview(server)
        verdict = None
        if preview is not None:
            picture, image_id = preview
            report("  judging...")
            verdict = await judge_picture(request, picture, judge_model or model, thinking)
        done = Round(number, note, verdict, time.perf_counter() - started, image_id)
        rounds.append(done)
        log_round(done, request, max_rounds)
        report_verdict(done, report)
        fails = done.failed
        if not fails:
            break
    return rounds


def report_verdict(done: Round, report: Report) -> None:
    """What the judge saw, how it differs from the request, then one line per check."""
    if done.verdict is None:
        report(f"  FAIL  brief: {NO_PICTURE}")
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
    ollama_url = ollama_url_from_env()
    for name, needs in models_from_env():
        ready = check_model(name, ollama_url, needs=needs)
        if not ready.ok:
            print(f"Problem: {ready.message}")
            return 1
    model = ollama_model(context_copy_name(model_from_env()), ollama_url)
    judge = ollama_model(context_copy_name(judge_model_from_env()), ollama_url)
    max_rounds = max_rounds_from_env()

    async with gimp_server() as server:
        ping = await call_json(server, "ping_gimp", {})
        if not ping.get("ok"):
            error = ping.get("error", {})
            print(
                f"Problem: {error.get('message', 'GIMP did not answer.')} {error.get('hint', '')}"
            )
            return 1
        before = await open_image_ids(server)  # the user's own images: never ours to show
        rounds = await run_loop(
            request,
            server,
            model,
            max_rounds,
            thinking_from_env(),
            lambda line: print(line, flush=True),
            judge_model=judge,
        )
        final = rounds[-1].image_id
        if await show_result(server, final, before):
            print(f"Opened image {final} in a GIMP window.")
    print(summary(rounds, max_rounds))
    return 0 if not rounds[-1].failed else 1
