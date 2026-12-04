r"""Watch the MCP server's activity log live: one line per tool call or gimp-agent round.

Run it in a second terminal while an LLM app uses GIMP:

    uv run python experiments/watch_activity.py             # the server's log file (setting)
    uv run python experiments/watch_activity.py --all       # show earlier calls first
    uv run python experiments/watch_activity.py C:\path\activity.jsonl

Stop with Ctrl+C. Example output:

    14:02:11  ping_gimp          ok        12 ms  {}
    14:02:13  get_preview        ok       480 ms  [picture]  {}
    14:02:15  execute_python     ERROR    310 ms  PythonDisabled: Python is turned off  {...}
    14:02:16  round 1/3          judging...
    14:02:40  round 1/3          FAIL   layout: the circle is not centered
                sees: a red circle in the bottom-right corner
                differs: the circle is not in the middle
                drawer: Drew a red circle.  (image 1, 23.4 s)
"""

import json
import sys
import time
from datetime import datetime
from pathlib import Path

from gimp_mcp.activity_reader import error_text, parse_event, read_new_lines, start_position
from gimp_mcp.bridge_client import JsonDict
from gimp_mcp.config import ACTIVITY_LOG_SETTING, log_path_from_env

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
    match event.get("event"):
        case "agent_round":  # written by gimp-agent after each verdict
            return format_round(clock, event)
        case "agent_phase":  # gimp-agent starts drawing or judging
            label = f"round {event['round']}/{event['max_rounds']}"
            return [f"{clock}  {label:<{TOOL_COLUMN}}  {event['phase']}..."]
        case "tools_listed":  # an app asked which tools there are
            return [f"{clock}  {'tools listed':<{TOOL_COLUMN}}  {len(event['tools'])} tools"]
    status = "ok" if event.get("ok") else "ERROR"
    error = f"{text}  " if (text := error_text(event)) else ""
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


def readable(line: str) -> list[str]:
    """One log line as display lines; a line we can't read is shown as it is."""
    event = parse_event(line)
    if event is None:
        return [f"(unreadable line) {line}"]
    try:
        return format_event(event)
    except (ValueError, KeyError, TypeError, AttributeError):
        return [f"(unreadable line) {line}"]


def main() -> None:
    """Print events as they arrive."""
    args = [a for a in sys.argv[1:] if a != "--all"]
    path = Path(args[0]) if args else log_path_from_env()  # the same file the server writes
    if path is None:
        print(f"The activity log is off ({ACTIVITY_LOG_SETTING}=off): nothing to watch.")
        return
    position = start_position(path, from_the_start="--all" in sys.argv)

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
