"""Starting gimp-agent from the page (gimp_viewer/agent_runner.py), with a fake agent.

The fake is a tiny Python command: it prints the request and the log path it was
given, then ends (or waits, for the busy and stop tests). No models, no GIMP.
"""

import sys
import time
from pathlib import Path

import pytest

from gimp_viewer.agent_runner import (
    MAX_OUTPUT_LINES,
    AgentRunner,
    RunBusyError,
    RunState,
    agent_command,
)

PRINTS = "import os, sys; print(sys.argv[1]); print(os.environ['GIMP_MCP_ACTIVITY_LOG'])"


def fake_agent(code: str):
    """A command builder that runs `code` with the request as its argument."""
    return lambda request: [sys.executable, "-c", code, request]


def wait_until_done(runner: AgentRunner) -> None:
    assert runner.process is not None
    runner.process.wait(timeout=30)


def test_a_run_prints_into_the_output_and_writes_to_the_pages_log(tmp_path: Path):
    log = tmp_path / "activity.jsonl"
    runner = AgentRunner(log_path=log, command=fake_agent(PRINTS), folder=tmp_path)

    runner.start("a red circle")
    wait_until_done(runner)

    status = runner.status()
    assert status.state is RunState.PASSED and status.request == "a red circle"
    assert status.output.splitlines() == ["a red circle", str(log)]


def test_a_failing_run_is_marked_failed(tmp_path: Path):
    runner = AgentRunner(
        log_path=tmp_path / "log", command=fake_agent("raise SystemExit(1)"), folder=tmp_path
    )

    runner.start("x")
    wait_until_done(runner)

    assert runner.status().state is RunState.FAILED


def test_only_one_run_at_a_time_and_stop_ends_it(tmp_path: Path):
    runner = AgentRunner(
        log_path=tmp_path / "log",
        command=fake_agent("import time; time.sleep(60)"),
        folder=tmp_path,
    )
    runner.start("slow")

    assert runner.is_running() and runner.status().state is RunState.RUNNING
    with pytest.raises(RunBusyError, match="slow"):
        runner.start("another")
    started = time.monotonic()
    runner.stop()

    assert not runner.is_running() and time.monotonic() - started < 10
    assert runner.status().state is RunState.FAILED


def test_nothing_started_yet(tmp_path: Path):
    status = AgentRunner(log_path=tmp_path / "log", folder=tmp_path).status()

    assert status.state is RunState.NONE and status.output == ""


def test_only_the_end_of_a_long_output_is_kept(tmp_path: Path):
    code = "for n in range(100): print(n)"
    runner = AgentRunner(log_path=tmp_path / "log", command=fake_agent(code), folder=tmp_path)

    runner.start("x")
    wait_until_done(runner)

    lines = runner.status().output.splitlines()
    assert len(lines) == MAX_OUTPUT_LINES and lines[-1] == "99"


def test_the_real_command_is_gimp_agent_with_this_python():
    assert agent_command("a red circle") == [
        sys.executable,
        "-m",
        "gimp_agent.cli",
        "a red circle",
    ]
