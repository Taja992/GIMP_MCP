"""Starts gimp-agent from the live page, one run at a time, and keeps what it prints.

A run is the same command as typing `gimp-agent "a red circle"`, started as its own
process (like Process.Start in C#): the page stays responsive while the model works
for minutes, a crash can't take the page down, and Stop just ends that process. Its
steps reach the page the usual way, through the activity log; what it prints (the
summary, a problem like "bridge not running") goes to a file the page shows.

One AgentRunner per page server (the page keeps it with st.cache_resource), so every
browser tab sees the same run and two runs never fight over the GPU.
"""

import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from gimp_agent.settings import page_run_environment

OUTPUT_FILE = "agent_output.txt"
MAX_OUTPUT_LINES = 40  # the end of what the run printed; the summary comes last

Command = Callable[[str], Sequence[str]]  # request -> the command line that draws it


def agent_command(request: str) -> list[str]:
    """`gimp-agent "<request>"` with this page's own Python (the same packages and .env)."""
    return [sys.executable, "-m", "gimp_agent.cli", request]


class RunState(StrEnum):
    """Where the latest run is."""

    NONE = "none"  # nothing started yet
    RUNNING = "running"
    PASSED = "passed"  # exit code 0: every check passed
    FAILED = "failed"  # any other exit code, or stopped


class RunBusyError(Exception):
    """A run is still going: only one at a time."""


@dataclass(frozen=True)
class RunStatus:
    """What the page shows about the latest run."""

    state: RunState
    request: str | None
    output: str  # the end of what it printed


class AgentRunner:
    """The one gimp-agent run of this page server: start it, read its state, stop it."""

    def __init__(
        self, *, log_path: Path, command: Command = agent_command, folder: Path | None = None
    ) -> None:
        """Set up a runner; nothing starts until start().

        Args:
            log_path: The activity log the page follows; runs write theirs there too.
            command: Builds a run's command line; tests pass a fake agent.
            folder: Where the output file goes; None means a new temp folder.
        """
        self.log_path = log_path
        self.command = command
        self.output_path = (folder or Path(tempfile.mkdtemp(prefix="gimp_viewer_"))) / OUTPUT_FILE
        self.process: subprocess.Popen[bytes] | None = None
        self.request: str | None = None

    def is_running(self) -> bool:
        """True while a started run hasn't finished."""
        return self.process is not None and self.process.poll() is None

    def start(self, request: str) -> None:
        """Start drawing `request`; its output goes to the output file.

        Raises:
            RunBusyError: A run is still going.
        """
        if self.is_running():
            raise RunBusyError(f"gimp-agent is still working on: {self.request}")
        with self.output_path.open("wb") as output:  # the child keeps its own copy
            self.process = subprocess.Popen(
                self.command(request),
                stdout=output,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                env=page_run_environment(self.log_path),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),  # no console on Windows
            )
        self.request = request

    def stop(self) -> None:
        """End the running run (its GIMP server closes with it: its input is gone)."""
        if self.is_running() and self.process is not None:
            self.process.terminate()
            self.process.wait()

    def status(self) -> RunStatus:
        """The latest run's state, its request and the end of its output."""
        if self.process is None:
            return RunStatus(RunState.NONE, None, "")
        code = self.process.poll()
        if code is None:
            state = RunState.RUNNING
        else:
            state = RunState.PASSED if code == 0 else RunState.FAILED
        return RunStatus(state, self.request, self.output_tail())

    def output_tail(self) -> str:
        """The last MAX_OUTPUT_LINES lines the run printed."""
        try:
            text = self.output_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        return "\n".join(text.splitlines()[-MAX_OUTPUT_LINES:])
