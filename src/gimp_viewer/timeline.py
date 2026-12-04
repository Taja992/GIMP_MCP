"""What the live page shows, worked out from activity log events: no Streamlit in here.

page.py only draws; every decision (which processes there are, which tools were used,
what gimp-agent is doing now, which picture belongs to a round) is a plain function
here, so it's tested without a browser. Like a view model in WPF/MVVM: the view binds
to it, the logic lives outside the view.

Events are the dicts activity.py and gimp-agent write (see ARCHITECTURE.md, "Activity log").
"""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from gimp_mcp.activity import pictures_folder
from gimp_mcp.activity_reader import parse_event, read_new_lines, start_position
from gimp_mcp.bridge_client import JsonDict

AGENT_EVENTS = ("agent_phase", "agent_round")  # written by gimp-agent, not the server


class Timeline:
    """The events read so far from one log file, oldest first, and where reading stopped.

    The page keeps one per browser tab (Streamlit's session_state) and calls refresh()
    every second: only new lines are read, earlier ones stay in `events`.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self.events: list[JsonDict] = []
        self.unreadable = 0  # lines that weren't events (shouldn't happen; counted, not shown)
        self._position = start_position(path, from_the_start=True)

    def refresh(self) -> int:
        """Read the lines added since last time; returns how many events arrived."""
        lines, self._position = read_new_lines(self.path, self._position)
        before = len(self.events)
        for line in lines:
            event = parse_event(line)
            if event is None:
                self.unreadable += 1
            else:
                self.events.append(event)
        return len(self.events) - before

    def picture_path(self, file: str) -> Path:
        """Where a picture named in a tool_call line is saved (it may be deleted by now)."""
        return pictures_folder(self.path) / file


@dataclass(frozen=True)
class Process:
    """One program that wrote to the log: an MCP server (one per app connection) or gimp-agent."""

    pid: int
    label: str  # e.g. "gimp-agent (pid 4242)", "MCP server, 34 tools (pid 4243)"


@dataclass(frozen=True)
class ToolUse:
    """How often one tool was called, and how many of those calls failed."""

    name: str
    calls: int
    failed: int


@dataclass(frozen=True)
class Picture:
    """A saved picture and what to write under it."""

    file: str
    caption: str


def clock(event: JsonDict) -> str:
    """The event's time on this computer's clock, like 14:02:11."""
    return datetime.fromisoformat(event["time"]).astimezone().strftime("%H:%M:%S")


def duration_text(milliseconds: int) -> str:
    """480 -> "480 ms", 23400 -> "23.4 s"."""
    return f"{milliseconds} ms" if milliseconds < 1000 else f"{milliseconds / 1000:.1f} s"


def processes(events: list[JsonDict]) -> list[Process]:
    """Every program in the log, in the order they first wrote, described by what they wrote."""
    tool_counts: dict[int, int] = {}
    agents: set[int] = set()
    order: list[int] = []
    for event in events:
        pid = event.get("pid")
        if not isinstance(pid, int):
            continue
        if pid not in order:
            order.append(pid)
        if event["event"] in AGENT_EVENTS:
            agents.add(pid)
        elif event["event"] == "tools_listed":
            tool_counts[pid] = len(event.get("tools", []))
    return [Process(pid, process_label(pid, pid in agents, tool_counts.get(pid))) for pid in order]


def process_label(pid: int, is_agent: bool, tool_count: int | None) -> str:
    """How the page names a process."""
    if is_agent:
        return f"gimp-agent (pid {pid})"
    tools = f", {tool_count} tools" if tool_count is not None else ""
    return f"MCP server{tools} (pid {pid})"


def from_processes(events: list[JsonDict], pids: set[int] | None) -> list[JsonDict]:
    """The events of these processes only; None means every process."""
    if pids is None:
        return events
    return [event for event in events if event.get("pid") in pids]


def offered_tools(events: list[JsonDict]) -> list[str]:
    """Every tool any app was offered (from tools_listed lines), in the server's order."""
    names: list[str] = []
    for event in events:
        if event["event"] == "tools_listed":
            names.extend(name for name in event.get("tools", []) if name not in names)
    return names


def tool_usage(events: list[JsonDict]) -> list[ToolUse]:
    """Every offered tool, plus any other tool called, with its call counts; most used first.

    Unused tools stay in the list with 0 calls, so the page can show what was available.
    """
    calls = [event for event in events if event["event"] == "tool_call"]
    used = Counter(event.get("tool") for event in calls)
    failed = Counter(event.get("tool") for event in calls if not event.get("ok"))
    names = offered_tools(events)
    names += [name for name in used if isinstance(name, str) and name not in names]
    usage = [ToolUse(name, used[name], failed[name]) for name in names]
    return sorted(usage, key=lambda use: -use.calls)  # stable: unused keep the server's order


def now_doing(events: list[JsonDict]) -> str | None:
    """What gimp-agent is busy with right now ("Round 2/3: judging"), or None if nothing.

    The newest gimp-agent line decides: a phase means it's still at it; a round means
    that round is finished.
    """
    agent_lines = [event for event in events if event["event"] in AGENT_EVENTS]
    if not agent_lines or agent_lines[-1]["event"] != "agent_phase":
        return None
    phase = agent_lines[-1]
    return f"Round {phase['round']}/{phase['max_rounds']}: {phase['phase']}"


def picture_of(event: JsonDict) -> Picture | None:
    """The picture a tool call sent, if one was saved."""
    file = event.get("picture_file") if event["event"] == "tool_call" else None
    if not file:
        return None
    return Picture(file, f"{event.get('tool', '?')} at {clock(event)}")


def latest_picture(events: list[JsonDict]) -> Picture | None:
    """The newest saved picture in these events."""
    return next(filter(None, map(picture_of, reversed(events))), None)


def picture_before(events: list[JsonDict], index: int) -> Picture | None:
    """The newest picture before events[index]: for a round, the one the judge just saw.

    gimp-agent takes the judge's preview right before judging, so it's the last picture
    written before the round's line.
    """
    return latest_picture(events[:index])


def failed_calls(events: list[JsonDict]) -> int:
    """How many tool calls failed."""
    return sum(1 for event in events if event["event"] == "tool_call" and not event.get("ok"))
