"""Activity log: one JSON line per tool call, so people (and later a frontend) can follow along.

Every tool call passes through `log_tool_calls`, an SDK middleware (like ASP.NET
Core middleware: it wraps each request and calls the next step). It times the
call, works out whether it succeeded, and appends an event to a file:

    {"schema": 1, "time": "2026-12-02T14:02:11.123+00:00", "event": "tool_call",
     "tool": "ping_gimp", "args": {}, "ok": true, "error_type": null,
     "error_message": null, "picture": false, "duration_ms": 12, "pid": 4242}

That line format is the contract for anything that reads the log (the
`experiments/watch_activity.py` viewer now, a frontend later). Add fields
freely; renaming or removing one means bumping SCHEMA_VERSION.

Never writes to stdout: in stdio mode stdout carries the MCP conversation.
"""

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

from gimp_mcp.bridge_client import JsonDict

SCHEMA_VERSION = 1  # bump when an event field is renamed or removed
MAX_TEXT_LENGTH = 200  # longer argument strings (e.g. Python code) and errors are cut to this
MAX_FILE_BYTES = 1_000_000  # start a new file after about 1 MB...
BACKUP_COUNT = 3  # ...and keep 3 old ones (activity.jsonl.1 to .3), then delete the oldest
# Where the log goes is a setting: config.log_path_from_env().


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

    def write(self, event: JsonDict) -> None:
        """Append one event as one line."""
        line = json.dumps(event, default=str)  # default=str: never fail on an odd value
        self._handler.handle(logging.makeLogRecord({"msg": line}))

    def close(self) -> None:
        """Flush and close the file."""
        self._handler.close()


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


async def log_tool_calls(ctx: ServerRequestContext[Any, Any], call_next: CallNext) -> HandlerResult:
    """Middleware: record every tool call in the activity log; pass everything else through."""
    activity: ActivityLog | None = getattr(ctx.lifespan_context, "activity", None)
    if ctx.method != "tools/call" or activity is None:
        return await call_next(ctx)

    params = ctx.params or {}
    started = time.perf_counter()
    how = Outcome(ok=False, error_type="ServerError")  # what gets logged if call_next raises
    try:
        result = await call_next(ctx)
        how = outcome(result)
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
                duration_ms=round((time.perf_counter() - started) * 1000),
            )
        )
