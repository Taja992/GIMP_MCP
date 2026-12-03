"""Activity log: one JSON line per tool call, so people (and later a frontend) can follow along.

Every tool call passes through `log_tool_calls`, an SDK middleware (like ASP.NET
Core middleware: it wraps each request and calls the next step). It times the
call, works out whether it succeeded, and appends an event to a file:

    {"schema": 1, "time": "2026-12-02T14:02:11.123+00:00", "event": "tool_call",
     "tool": "ping_gimp", "args": {}, "ok": true, "error_type": null,
     "duration_ms": 12, "pid": 4242}

That line format is the contract for anything that reads the log (the
`experiments/watch_activity.py` viewer now, a frontend later). Add fields
freely; renaming or removing one means bumping SCHEMA_VERSION.

Never writes to stdout: in stdio mode stdout carries the MCP conversation.
"""

import json
import logging
import os
import sys
import time
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from mcp.server.context import CallNext, HandlerResult, ServerRequestContext

JsonDict = dict[str, Any]

SCHEMA_VERSION = 1  # bump when an event field is renamed or removed
MAX_TEXT_LENGTH = 200  # longer argument strings (e.g. Python code) are cut to this
MAX_FILE_BYTES = 1_000_000  # start a new file after about 1 MB...
BACKUP_COUNT = 3  # ...and keep 3 old ones (activity.jsonl.1 to .3), then delete the oldest


def default_log_path() -> Path:
    """The usual place for this computer's log files, in a gimp-mcp folder."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Logs"
    else:
        base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
    return base / "gimp-mcp" / "activity.jsonl"


def log_path_from_env() -> Path | None:
    """Read GIMP_MCP_ACTIVITY_LOG: a file path, "off" for no log, unset for the default."""
    value = os.environ.get("GIMP_MCP_ACTIVITY_LOG", "").strip()
    if value.lower() in {"off", "0", "false", "no"}:
        return None
    return Path(value) if value else default_log_path()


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
        name: (
            f"{value[:MAX_TEXT_LENGTH]}... (+{len(value) - MAX_TEXT_LENGTH} chars)"
            if isinstance(value, str) and len(value) > MAX_TEXT_LENGTH
            else value
        )
        for name, value in arguments.items()
    }


def outcome(result: HandlerResult) -> tuple[bool, str | None]:
    """Work out (ok, error_type) from a tool call's reply.

    Our tools report problems as {"ok": false, "error": {"type": ...}}, either as
    structured content or as JSON text (tools that return images). The SDK marks
    its own failures (bad arguments, unknown tool) with isError.
    """
    if not isinstance(result, dict):
        return True, None
    if result.get("isError"):
        return False, "ToolError"
    reply = result.get("structuredContent")
    if reply is None:  # no structured content: look for our JSON in the text blocks
        for block in result.get("content", []):
            if block.get("type") == "text":
                try:
                    reply = json.loads(block["text"])
                except ValueError:
                    continue  # plain text, not our JSON
                break
    if isinstance(reply, dict) and reply.get("ok") is False:
        return False, reply.get("error", {}).get("type", "UnknownError")
    return True, None


async def log_tool_calls(ctx: ServerRequestContext[Any, Any], call_next: CallNext) -> HandlerResult:
    """Middleware: record every tool call in the activity log; pass everything else through."""
    activity: ActivityLog | None = getattr(ctx.lifespan_context, "activity", None)
    if ctx.method != "tools/call" or activity is None:
        return await call_next(ctx)

    params = ctx.params or {}
    started = time.perf_counter()
    ok, error_type = False, "ServerError"  # what gets logged if call_next raises
    try:
        result = await call_next(ctx)
        ok, error_type = outcome(result)
        return result
    finally:  # runs whether the call returned or raised
        activity.write(
            new_event(
                "tool_call",
                tool=params.get("name"),
                args=summarize_args(params.get("arguments", {})),
                ok=ok,
                error_type=error_type,
                duration_ms=round((time.perf_counter() - started) * 1000),
            )
        )
