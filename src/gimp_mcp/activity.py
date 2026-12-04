"""Activity log: one JSON line per event, so people (and the live page) can follow along.

Every tool call passes through `log_tool_calls`, an SDK middleware (like ASP.NET
Core middleware: it wraps each request and calls the next step). It times the
call, works out whether it succeeded, saves the picture it sent (if any) and
appends an event to a file:

    {"schema": 1, "time": "2026-12-02T14:02:11.123+00:00", "event": "tool_call",
     "tool": "ping_gimp", "args": {}, "ok": true, "error_type": null,
     "error_message": null, "picture": false, "picture_file": null,
     "duration_ms": 12, "pid": 4242}

`log_tool_list` adds a "tools_listed" line when an app asks which tools there are.
gimp-agent adds "agent_phase" and "agent_round" lines (append_event).

That line format is the contract for anything that reads the log
(`activity_reader.py`, used by `experiments/watch_activity.py` and the gimp_viewer
page). Add fields freely; renaming or removing one means bumping SCHEMA_VERSION.

Never writes to stdout: in stdio mode stdout carries the MCP conversation.
"""

import base64
import itertools
import json
import logging
import os
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from mcp.server.context import CallNext, HandlerResult, ServerRequestContext
from mcp.types import ListToolsResult

from gimp_mcp.bridge_client import JsonDict

SCHEMA_VERSION = 1  # bump when an event field is renamed or removed
MAX_TEXT_LENGTH = 200  # longer argument strings (e.g. Python code) and errors are cut to this
MAX_FILE_BYTES = 1_000_000  # start a new file after about 1 MB...
BACKUP_COUNT = 3  # ...and keep 3 old ones (activity.jsonl.1 to .3), then delete the oldest
MAX_PICTURES = 200  # pictures kept next to the log (~100-200 KB each); older ones are deleted
# Where the log goes is a setting: config.log_path_from_env().


def pictures_folder(log_path: Path) -> Path:
    """Where the pictures of this log are saved: activity.jsonl -> activity_pictures/."""
    return log_path.with_name(f"{log_path.stem}_pictures")


class ActivityLog:
    """Appends events to a JSON Lines file that rolls over when it gets big."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Python's logging module brings a ready-made rotating file writer. We use it
        # directly, not through the global logging setup, so each server run owns
        # (and closes) its own file.
        self._handler = RotatingFileHandler(
            path, maxBytes=MAX_FILE_BYTES, backupCount=BACKUP_COUNT, encoding="utf-8"
        )
        self._pictures = pictures_folder(path)
        self._numbers = itertools.count(1)  # keeps two pictures in the same instant apart

    def write(self, event: JsonDict) -> None:
        """Append one event as one line."""
        line = json.dumps(event, default=str)  # default=str: never fail on an odd value
        self._handler.handle(logging.makeLogRecord({"msg": line}))

    def save_picture(self, png: bytes) -> str | None:
        """Save a picture the server sent; returns its file name, None if it couldn't be saved.

        Names start with the time, so sorting them sorts them by age: the oldest beyond
        MAX_PICTURES are deleted. A full disk never breaks the tool call: no picture, that's all.
        """
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
        name = f"{stamp}_{os.getpid()}_{next(self._numbers)}.png"
        try:
            self._pictures.mkdir(parents=True, exist_ok=True)
            (self._pictures / name).write_bytes(png)
            for old in sorted(self._pictures.glob("*.png"))[:-MAX_PICTURES]:
                old.unlink(missing_ok=True)  # another server may have deleted it already
        except OSError:
            return None
        return name

    def close(self) -> None:
        """Flush and close the file."""
        self._handler.close()


def activity_of(ctx: ServerRequestContext[Any, Any]) -> ActivityLog | None:
    """This connection's activity log; None when the log is turned off."""
    return getattr(ctx.lifespan_context, "activity", None)


def new_event(kind: str, **fields: object) -> JsonDict:
    """An event with the fields every line has (schema, time, event, pid) around `fields`.

    The one place that builds them, so the server's lines and gimp-agent's can't drift.
    """
    return {
        "schema": SCHEMA_VERSION,
        "time": datetime.now(UTC).isoformat(timespec="milliseconds"),
        "event": kind,
        **fields,
        "pid": os.getpid(),  # tells apart two processes writing at once (two LLM apps, the agent)
    }


def append_event(path: Path, event: JsonDict) -> None:
    """Append one event from another process (gimp-agent), next to the server's lines.

    Opens, writes and closes each time instead of keeping a RotatingFileHandler: two
    processes rotating the same file would clash on Windows. The server does the
    rotating; this just writes to whatever file is current.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(event, default=str) + "\n")


def summarize_args(arguments: object) -> object:
    """The tool's arguments, with long text cut short so the log stays small."""
    if not isinstance(arguments, dict):
        return arguments
    return {
        name: shortened(value) if isinstance(value, str) else value
        for name, value in arguments.items()
    }


@dataclass(frozen=True)
class Outcome:
    """How a tool call went, as the log records it."""

    ok: bool
    error_type: str | None = None
    error_message: str | None = None  # cut to MAX_TEXT_LENGTH
    picture: bool = False  # the reply carried an image


def shortened(text: str) -> str:
    """`text`, cut to MAX_TEXT_LENGTH characters with a note of how much was left out."""
    if len(text) <= MAX_TEXT_LENGTH:
        return text
    return f"{text[:MAX_TEXT_LENGTH]}... (+{len(text) - MAX_TEXT_LENGTH} chars)"


def outcome(result: HandlerResult) -> Outcome:
    """Work out how a tool call went from its reply.

    Our tools report problems as {"ok": false, "error": {"type", "message"}}, either as
    structured content or as JSON text (tools that return images). The SDK marks
    its own failures (bad arguments, unknown tool) with isError, its message as text.
    """
    if not isinstance(result, dict):
        return Outcome(ok=True)
    content = result.get("content", [])
    texts = [block["text"] for block in content if block.get("type") == "text"]
    picture = any(block.get("type") == "image" for block in content)
    if result.get("isError"):
        message = shortened(texts[0]) if texts else None
        return Outcome(ok=False, error_type="ToolError", error_message=message)
    reply = result.get("structuredContent")
    if reply is None:  # no structured content: look for our JSON in the text blocks
        for text in texts:
            try:
                reply = json.loads(text)
            except ValueError:
                continue  # plain text, not our JSON
            break
    if isinstance(reply, dict) and reply.get("ok") is False:
        error = reply.get("error", {})
        message = error.get("message")
        return Outcome(
            ok=False,
            error_type=error.get("type", "UnknownError"),
            error_message=shortened(message) if isinstance(message, str) else None,
            picture=picture,
        )
    return Outcome(ok=True, picture=picture)


def sent_picture(result: HandlerResult) -> bytes | None:
    """The PNG a tool reply carried (our tools send at most one), or None."""
    if not isinstance(result, dict):
        return None
    for block in result.get("content", []):
        if block.get("type") == "image":
            return base64.b64decode(block["data"])
    return None


async def log_tool_calls(ctx: ServerRequestContext[Any, Any], call_next: CallNext) -> HandlerResult:
    """Middleware: record every tool call in the activity log; pass everything else through."""
    activity = activity_of(ctx)
    if ctx.method != "tools/call" or activity is None:
        return await call_next(ctx)

    params = ctx.params or {}
    started = time.perf_counter()
    how = Outcome(ok=False, error_type="ServerError")  # what gets logged if call_next raises
    picture_file = None
    try:
        result = await call_next(ctx)
        how = outcome(result)
        png = sent_picture(result)
        picture_file = activity.save_picture(png) if png else None
        return result
    finally:  # runs whether the call returned or raised
        activity.write(
            new_event(
                "tool_call",
                tool=params.get("name"),
                args=summarize_args(params.get("arguments", {})),
                ok=how.ok,
                error_type=how.error_type,
                error_message=how.error_message,
                picture=how.picture,
                picture_file=picture_file,  # in pictures_folder(log path); None: no picture
                duration_ms=round((time.perf_counter() - started) * 1000),
            )
        )


def listed_tool_names(result: HandlerResult) -> list[str]:
    """The tool names in a tools/list reply (a wire dict, or the SDK's pydantic result)."""
    if isinstance(result, ListToolsResult):
        return [tool.name for tool in result.tools]
    if isinstance(result, dict):
        return [tool["name"] for tool in result.get("tools", [])]
    return []


async def log_tool_list(ctx: ServerRequestContext[Any, Any], call_next: CallNext) -> HandlerResult:
    """Middleware: record which tools an app was offered (lite 16, full 34) when it asks."""
    result = await call_next(ctx)
    activity = activity_of(ctx)
    if ctx.method == "tools/list" and activity is not None:
        activity.write(new_event("tools_listed", tools=listed_tool_names(result)))
    return result
