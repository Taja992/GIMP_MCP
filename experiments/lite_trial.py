"""Lite trial: can a small local model drive our tools? Needs Ollama and a GIMP bridge.

Acts like a minimal chat app: starts our server with a profile (GIMP_MCP_PROFILE), hands
the model (the -16k copy of GIMP_AGENT_MODEL from .env) the tool list and the server
instructions as the server sends them, and runs a few fixed requests, each in a fresh
chat. Unlike gimp-agent, nothing is filtered: the model sees every reply, "next"
checklist included, and decides itself when it is done. Afterwards the gimp-agent
judge scores each final picture. Run it before and after changing tools or their
descriptions:

    uv run python experiments/lite_trial.py                  # lite, then full
    uv run python experiments/lite_trial.py --profile lite   # one profile

The bridge port comes from .env (GIMP_MCP_PORT); to use a test GIMP instead of your
own, set it for this run only, e.g. in Git Bash: GIMP_MCP_PORT=10009 uv run python ...

Per request it prints the tool calls (and how often the model looked again with
get_preview), the bad calls (refused by the argument schema, or answered
{"ok": false}), the model's final answer, how many model requests it took, and the
input tokens Ollama counted: on the first request (tool list + instructions +
request) and at the peak (how full the context got). The final pictures are saved in a temp folder.
"""

import argparse
import asyncio
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import pydantic_ai
from fastmcp.client.transports import StdioTransport
from pydantic_ai import Agent, OutputTokenLimitExceeded, UsageLimitExceeded, capture_run_messages
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models import Model
from pydantic_ai.settings import ModelSettings
from pydantic_ai.usage import UsageLimits

from gimp_agent.draw import MAX_ANSWER_TOKENS
from gimp_agent.gimp_client import open_image_ids, ping_problem, take_preview
from gimp_agent.judge import VerdictCutOffError, judge_picture
from gimp_agent.model_check import context_copy_name
from gimp_agent.ollama import ollama_model
from gimp_agent.settings import (
    judge_model_from_env,
    load_settings,
    model_from_env,
    ollama_url_from_env,
    server_environment,
)
from gimp_mcp.config import FULL, LITE, PROFILES, Profile

MAX_TOOL_CALLS = 15  # per request: room for 3 rounds of change + look, not for a loop
EDIT_SOURCE = Path(__file__).parent / "judge_eval" / "square_and_circle.png"
# A tool reply PydanticAI marks this way had bad arguments (the schema refused them) or
# an MCP error; the model is asked to call again.
REFUSED_OUTCOMES = ("retried", "failed")
PICTURES = Path(tempfile.gettempdir()) / "gimp_mcp_lite_trial"
ANSWER_CHARS = 300  # of the model's final answer, printed: does it judge, and how?


@dataclass(frozen=True)
class Case:
    """One request as the user would type it, and what the judge should expect."""

    name: str
    prompt: str
    expected: str  # for the judge: what the finished picture must show


CASES = (
    Case(
        "circle",
        "Make a 512x512 white image with a red circle in the middle.",
        "a red circle in the middle of a white 512x512 image",
    ),
    Case(
        "banner",
        'Make an 800x400 dark blue banner with the title "Hello GIMP" in white, centered.',
        'a dark blue 800x400 banner with the white title "Hello GIMP" in the middle',
    ),
    Case(
        "smiley",
        "Make a 512x512 white image with a yellow smiley face: two black eyes and a smile.",
        "a yellow smiley face centered on a white 512x512 image, with two black eyes and a "
        "black smile",
    ),
    Case(
        "photo",
        f"Open the image {EDIT_SOURCE.as_posix()}, make it black and white, then flip it "
        "horizontally.",
        # "Black and white" may mean gray shapes (desaturate) or white ones (threshold).
        "a picture without any color on a black background: a gray or white square in the "
        "top-right corner and a gray or white circle in the bottom-left corner",
    ),
)


@dataclass(frozen=True)
class Calls:
    """What the model did in one chat, counted from its messages."""

    tools: tuple[str, ...]  # tool calls in order
    refused: int  # calls refused before our tool ran (bad arguments); the model retries
    failed: int  # calls our tools answered with {"ok": false}
    model_requests: int
    first_tokens: int | None  # input tokens of the first request; None if not counted
    peak_tokens: int | None  # the most input tokens of any request
    had_instructions: bool  # did the server instructions reach the model?
    answer: str  # the model's last words to the user ("" if it never answered)

    @property
    def looks(self) -> int:
        """How often the model asked for a picture itself (get_preview)."""
        return self.tools.count("get_preview")


def is_failed_reply(content: object) -> bool:
    """True for a tool reply with "ok": false (alone, or next to a picture)."""
    if isinstance(content, dict):
        return content.get("ok") is False
    if isinstance(content, list):
        return any(is_failed_reply(part) for part in content)
    return False


def count_calls(messages: list[ModelMessage]) -> Calls:
    """Count the tool calls, bad calls and tokens in one chat's messages."""
    tools: list[str] = []
    refused = failed = 0
    tokens: list[int] = []
    had_instructions = False
    answer = ""
    for message in messages:
        if isinstance(message, ModelResponse):
            tools += [part.tool_name for part in message.parts if isinstance(part, ToolCallPart)]
            text = "".join(part.content for part in message.parts if isinstance(part, TextPart))
            answer = text.strip() or answer  # the last thing it said wins
            if message.usage.input_tokens:
                tokens.append(message.usage.input_tokens)
            continue
        # Otherwise a ModelRequest: what was sent to the model (prompt, tool replies).
        had_instructions = had_instructions or bool(message.instructions)
        for part in message.parts:
            if not isinstance(part, ToolReturnPart):
                continue
            if part.outcome in REFUSED_OUTCOMES:  # PydanticAI couldn't run the call
                refused += 1
            elif is_failed_reply(part.content):  # our tool ran and said what was wrong
                failed += 1
    return Calls(
        tools=tuple(tools),
        refused=refused,
        failed=failed,
        model_requests=sum(isinstance(message, ModelResponse) for message in messages),
        first_tokens=tokens[0] if tokens else None,
        peak_tokens=max(tokens) if tokens else None,
        had_instructions=had_instructions,
        answer=answer,
    )


@dataclass(frozen=True)
class Outcome:
    """One request's result."""

    case: Case
    calls: Calls
    seconds: float
    stopped: str | None  # why the chat was cut off, if it was
    verdict: str  # "PASS", "FAIL: ...", or why there was nothing to judge


def server_with(profile: Profile) -> MCPToolset:
    """Our server as a chat app starts it, with this profile; it sends its instructions.

    Not gimp_client.gimp_server(): that one drops the "next" checklist from replies,
    and a chat app's model sees it.
    """
    transport = StdioTransport(
        command=sys.executable,
        args=["-m", "gimp_mcp.server"],
        env=server_environment(profile=profile),
    )
    return MCPToolset(transport, include_instructions=True)


async def chat(case: Case, server: MCPToolset, model: Model) -> tuple[Calls, str | None]:
    """One fresh chat with the request; the model works until it answers or hits a limit."""
    agent = Agent(model, toolsets=[server])
    stopped = None
    with capture_run_messages() as messages:  # kept even when the run stops with an error
        try:
            await agent.run(
                case.prompt,
                usage_limits=UsageLimits(tool_calls_limit=MAX_TOOL_CALLS),
                model_settings=ModelSettings(max_tokens=MAX_ANSWER_TOKENS),
            )
        except UsageLimitExceeded:
            stopped = f"stopped after {MAX_TOOL_CALLS} tool calls"
        except OutputTokenLimitExceeded:
            stopped = f"an answer passed {MAX_ANSWER_TOKENS} tokens"
    return count_calls(messages), stopped


async def judge_result(
    case: Case, server: MCPToolset, judge: Model, before: set[int], folder: Path
) -> str:
    """Save the picture of the image this chat made and let the judge score it."""
    preview = await take_preview(server)
    if preview is None or preview.image_id in before:
        return "no new image"
    (folder / f"{case.name}.png").write_bytes(preview.png)
    try:
        verdict = await judge_picture(case.expected, preview.png, judge)
    except VerdictCutOffError:
        return "not judged (the judge's answer was cut off)"
    failed = verdict.failed()
    if not failed:
        return "PASS"
    return "FAIL: " + "; ".join(f"{check}: {reason}" for check, reason in failed.items())


def describe(profile: str, outcome: Outcome) -> str:
    """One request's result as a few readable lines."""
    calls = outcome.calls
    tokens = f"first {calls.first_tokens}, peak {calls.peak_tokens}"
    lines = [
        f"{profile:<5} {outcome.case.name:<7} {outcome.verdict.split(':')[0]:<12}"
        f"{outcome.seconds:4.0f} s  {calls.model_requests} model requests  tokens {tokens}",
        f"      tools: {', '.join(calls.tools) or '(none)'}  ({calls.looks} looks)",
        f"      bad calls: {calls.refused} refused, {calls.failed} failed"
        + ("" if calls.had_instructions else "  (server instructions NOT sent)"),
    ]
    if outcome.stopped:
        lines.append(f"      {outcome.stopped}")
    if outcome.verdict.startswith("FAIL"):
        lines.append(f"      {outcome.verdict}")
    answer = " ".join(calls.answer.split())  # one line
    lines.append(f"      answer: {answer[:ANSWER_CHARS] or '(none)'}")
    return "\n".join(lines)


async def run_profile(profile: Profile, model: Model, judge: Model) -> list[Outcome] | None:
    """Every case with one profile; None if GIMP didn't answer."""
    folder = PICTURES / profile
    folder.mkdir(parents=True, exist_ok=True)
    outcomes = []
    async with server_with(profile) as server:
        problem = await ping_problem(server)
        if problem:
            print(f"Problem: {problem}")
            return None
        for case in CASES:
            before = await open_image_ids(server)
            started = time.perf_counter()
            calls, stopped = await chat(case, server, model)
            seconds = time.perf_counter() - started
            verdict = await judge_result(case, server, judge, before, folder)
            outcome = Outcome(case, calls, seconds, stopped, verdict)
            print(describe(profile, outcome), flush=True)
            outcomes.append(outcome)
    return outcomes


def summary(profile: str, outcomes: list[Outcome]) -> str:
    """One line per profile: passes, bad calls, tokens, time."""
    passed = sum(outcome.verdict == "PASS" for outcome in outcomes)
    bad = sum(outcome.calls.refused + outcome.calls.failed for outcome in outcomes)
    first = [outcome.calls.first_tokens or 0 for outcome in outcomes]
    peak = max((outcome.calls.peak_tokens or 0 for outcome in outcomes), default=0)
    seconds = sum(outcome.seconds for outcome in outcomes)
    return (
        f"{profile:<5} {passed}/{len(outcomes)} passed, {bad} bad calls, first request "
        f"~{sum(first) // max(len(first), 1)} tokens, peak {peak}, {seconds:.0f} s"
    )


async def main() -> int:
    """Run the trial for the chosen profiles and print a summary."""
    parser = argparse.ArgumentParser(description="Can a small local model drive our tools?")
    parser.add_argument("--profile", choices=PROFILES, help="one profile (default: lite, full)")
    chosen: Profile | None = parser.parse_args().profile
    profiles: list[Profile] = [chosen] if chosen else [LITE, FULL]
    pydantic_ai.BANNER_ENABLED = False
    problem = load_settings()  # the same .env as gimp-agent
    if problem:
        print(f"Problem: {problem}")
        return 1
    url = ollama_url_from_env()
    model = ollama_model(context_copy_name(model_from_env()), url)
    judge = ollama_model(context_copy_name(judge_model_from_env()), url)
    print(f"Lite trial with {model.model_name}; pictures in {PICTURES}\n")
    results = {}
    for profile in profiles:
        outcomes = await run_profile(profile, model, judge)
        if outcomes is None:
            return 1
        results[profile] = outcomes
        print()
    for profile, outcomes in results.items():
        print(summary(profile, outcomes))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
