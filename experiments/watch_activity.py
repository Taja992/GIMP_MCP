r"""Watch the MCP server's activity log live: one line per tool call or gimp-agent round.

Run it in a second terminal while an LLM app uses GIMP:

    uv run python experiments/watch_activity.py             # the server's log file (setting)
    uv run python experiments/watch_activity.py --all       # show earlier calls first
    uv run python experiments/watch_activity.py C:\path\activity.jsonl

Stop with Ctrl+C. Example output:

    14:02:11  ping_gimp          ok        12 ms  {}
    14:02:13  get_preview        ok       480 ms  [picture]  {}
    14:02:15  execute_python     ERROR    310 ms  PythonDisabled: Python is turned off  {...}
    14:02:40  round 1/3          FAIL   layout: the circle is not centered
                sees: a red circle in the bottom-right corner
                differs: the circle is not in the middle
                drawer: Drew a red circle.  (image 1, 23.4 s)
"""

import json
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from gimp_mcp.config import ACTIVITY_LOG_SETTING, log_path_from_env

JsonDict = dict[str, Any]

POLL_SECONDS = 0.5
TOOL_COLUMN = 17  # the longest tool name, search_procedures (a test keeps this up to date)
MAX_ARGS_TEXT = 80
MAX_REASONS_TEXT = 100
DETAIL_INDENT = " " * 12  # under the tool column


def cut(text: str, length: int) -> str:
    """`text`, cut to `length` characters with "..." at the end."""
    return text if len(text) <= length else text[: length - 3] + "..."


def format_event(event: JsonDict) -> list[str]:
    """Turn one log event into readable lines: one for a tool call, a few for a round."""
    clock = datetime.fromisoformat(event["time"]).astimezone().strftime("%H:%M:%S")
    if event.get("event") == "agent_round":  # written by gimp-agent after each verdict
        return format_round(clock, event)
    status = "ok" if event.get("ok") else "ERROR"
    error = ""
    if event.get("error_type"):
        message = " ".join((event.get("error_message") or "").split())  # SDK messages span lines
        error = f"{event['error_type']}: {message}  " if message else f"{event['error_type']}  "
    picture = "[picture]  " if event.get("picture") else ""
    args = cut(json.dumps(event.get("args", {})), MAX_ARGS_TEXT)
    tool = event.get("tool", "?")
    duration = event.get("duration_ms", 0)
    return [
        f"{clock}  {tool:<{TOOL_COLUMN}}  {status:<5}  {duration:>6} ms  {error}{picture}{args}"
    ]


def format_round(clock: str, event: JsonDict) -> list[str]:
    """A round: its verdict, then what the judge saw and what the drawer said."""
    label = f"round {event['round']}/{event['max_rounds']}"
    if event.get("passed"):
        verdict = "PASS   all checks passed"
    else:
        reasons = "; ".join(f"{name}: {reason}" for name, reason in event["failed"].items())
        verdict = f"FAIL   {cut(reasons, MAX_REASONS_TEXT)}"
    lines = [f"{clock}  {label:<{TOOL_COLUMN}}  {verdict}"]
    if event.get("description"):
        lines.append(f"{DETAIL_INDENT}sees: {event['description']}")
    lines.extend(f"{DETAIL_INDENT}differs: {d}" for d in event.get("differences") or [])
    image = event.get("image_id")
    where = f"image {image}" if image is not None else "no picture"
    seconds = event.get("duration_ms", 0) / 1000
    lines.append(f"{DETAIL_INDENT}drawer: {event.get('note', '')}  ({where}, {seconds:.1f} s)")
    return lines


@dataclass(frozen=True)
class Position:
    """Where reading stopped: which file (its identity) and how far into it."""

    file_id: tuple[int, int] | None  # (device, file number); None while there's no file
    offset: int


def file_id(path: Path) -> tuple[int, int] | None:
    """The file's identity, which stays the same when it's renamed; None if it's missing."""
    try:
        status = path.stat()
    except OSError:
        return None
    return status.st_dev, status.st_ino


def rotated(path: Path) -> Path:
    """Where the server moves a full log: activity.jsonl -> activity.jsonl.1."""
    return path.with_name(path.name + ".1")


def read_from(path: Path, offset: int, *, to_the_end: bool = False) -> tuple[list[str], int]:
    """Lines after `offset`, and the offset after them.

    A last line without its newline is still being written: it's left for next time,
    unless `to_the_end` (a file nobody writes to any more).
    """
    try:
        with path.open("rb") as file:
            if os.fstat(file.fileno()).st_size < offset:  # same file, emptied: start over
                offset = 0
            file.seek(offset)
            data = file.read()
    except OSError:  # renamed or deleted between looking and opening
        return [], offset
    if not to_the_end:
        complete, newline, _partial = data.rpartition(b"\n")
        if not newline:
            return [], offset
        data = complete + newline
    # errors="replace": one broken byte shows as a question mark instead of stopping the viewer
    return data.decode("utf-8", errors="replace").splitlines(), offset + len(data)


def read_new_lines(path: Path, position: Position) -> tuple[list[str], Position]:
    """Read lines added since `position`; return them and the new position.

    Opens and closes the file every time: on Windows, keeping it open would stop the
    server from starting a fresh file when this one gets big. When it does, the file
    we were reading is now activity.jsonl.1: finish it first, then start the new one.
    """
    current = file_id(path)
    lines: list[str] = []
    if position.file_id is not None and current != position.file_id:
        old = rotated(path)
        if file_id(old) == position.file_id:
            lines, _ = read_from(old, position.offset, to_the_end=True)
        position = Position(current, 0)
    if current is None:
        return lines, Position(None, 0)
    more, offset = read_from(path, position.offset)
    return lines + more, Position(current, offset)


def readable(line: str) -> list[str]:
    """One log line as display lines; a line we can't read is shown as it is."""
    try:
        return format_event(json.loads(line))
    except (ValueError, KeyError, TypeError, AttributeError):
        return [f"(unreadable line) {line}"]


def main() -> None:
    """Print events as they arrive."""
    args = [a for a in sys.argv[1:] if a != "--all"]
    path = Path(args[0]) if args else log_path_from_env()  # the same file the server writes
    if path is None:
        print(f"The activity log is off ({ACTIVITY_LOG_SETTING}=off): nothing to watch.")
        return
    start = 0 if "--all" in sys.argv or not path.exists() else path.stat().st_size
    position = Position(file_id(path), start)

    print(f"Watching {path} (Ctrl+C to stop)")
    try:
        while True:
            lines, position = read_new_lines(path, position)
            for line in lines:
                for shown in readable(line):
                    print(shown, flush=True)
            time.sleep(POLL_SECONDS)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
