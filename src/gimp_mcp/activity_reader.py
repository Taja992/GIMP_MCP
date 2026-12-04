"""Follow the activity log as it grows: the reading side of activity.py's line format.

Shared by the terminal viewer (experiments/watch_activity.py) and the live page
(gimp_viewer), so "read only the new lines, even across a rollover" exists once.
Like a FileSystemWatcher + StreamReader pair in .NET, but polling: call
read_new_lines every half second with the Position it gave you last time.
"""

import json
import os
from dataclasses import dataclass
from pathlib import Path

from gimp_mcp.bridge_client import JsonDict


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


def start_position(path: Path, *, from_the_start: bool) -> Position:
    """Where to begin: the file's start (show earlier events) or its end (only new ones)."""
    if from_the_start or not path.exists():
        return Position(file_id(path), 0)
    return Position(file_id(path), path.stat().st_size)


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


def error_text(event: JsonDict) -> str | None:
    """A failed tool call's error type and message on one line; None if it didn't fail."""
    kind = event.get("error_type")
    if not kind:
        return None
    message = " ".join((event.get("error_message") or "").split())  # SDK messages span lines
    return f"{kind}: {message}" if message else kind


def parse_event(line: str) -> JsonDict | None:
    """One log line as an event; None for a line that isn't one (a reader shows it as text)."""
    try:
        event = json.loads(line)
    except ValueError:
        return None
    return event if isinstance(event, dict) and "event" in event else None
