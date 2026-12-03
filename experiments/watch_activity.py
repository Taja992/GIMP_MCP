r"""Watch the MCP server's activity log live: one line per tool call or gimp-agent round.

Run it in a second terminal while an LLM app uses GIMP:

    uv run python experiments/watch_activity.py             # the server's log file (setting)
    uv run python experiments/watch_activity.py --all       # show earlier calls first
    uv run python experiments/watch_activity.py C:\path\activity.jsonl

Stop with Ctrl+C. Example output:

    14:02:11  ping_gimp       ok        12 ms  {}
    14:02:15  execute_python  ERROR    310 ms  PythonDisabled  {"code": "print(1)"}
    14:02:40  round 1/3       FAIL   layout: the circle is not centered
"""

import json
import sys
import time
from datetime import datetime
from pathlib import Path

from gimp_mcp.config import ACTIVITY_LOG_SETTING, log_path_from_env

POLL_SECONDS = 0.5


def format_event(event: dict) -> str:
    """Turn one log event into one readable line."""
    clock = datetime.fromisoformat(event["time"]).astimezone().strftime("%H:%M:%S")
    if event.get("event") == "agent_round":  # written by gimp-agent after each verdict
        label = f"round {event['round']}/{event['max_rounds']}"
        if event.get("passed"):
            return f"{clock}  {label:<14}  PASS   all checks passed"
        failed = "; ".join(f"{name}: {reason}" for name, reason in event["failed"].items())
        if len(failed) > 100:
            failed = failed[:97] + "..."
        return f"{clock}  {label:<14}  FAIL   {failed}"
    status = "ok" if event.get("ok") else "ERROR"
    error = f"{event['error_type']}  " if event.get("error_type") else ""
    args = json.dumps(event.get("args", {}))
    if len(args) > 80:
        args = args[:77] + "..."
    return f"{clock}  {event.get('tool', '?'):<14}  {status:<5}  {event.get('duration_ms', 0):>6} ms  {error}{args}"


def read_new_lines(path: Path, position: int) -> tuple[list[str], int]:
    """Read lines added since `position`; return them and the new position.

    Opens and closes the file every time: on Windows, keeping it open would stop
    the server from starting a fresh file when this one gets big.
    """
    if not path.exists():
        return [], 0
    if path.stat().st_size < position:  # the server started a fresh file
        position = 0
    with path.open("rb") as file:
        file.seek(position)
        data = file.read()
    complete, _, _partial = data.rpartition(b"\n")  # leave a half-written line for next time
    if not complete and b"\n" not in data:
        return [], position
    lines = complete.decode("utf-8").splitlines()
    return lines, position + len(complete) + 1


def main() -> None:
    """Print events as they arrive."""
    args = [a for a in sys.argv[1:] if a != "--all"]
    path = Path(args[0]) if args else log_path_from_env()  # the same file the server writes
    if path is None:
        print(f"The activity log is off ({ACTIVITY_LOG_SETTING}=off): nothing to watch.")
        return
    show_all = "--all" in sys.argv
    position = 0 if show_all or not path.exists() else path.stat().st_size

    print(f"Watching {path} (Ctrl+C to stop)")
    try:
        while True:
            lines, position = read_new_lines(path, position)
            for line in lines:
                try:
                    print(format_event(json.loads(line)), flush=True)
                except (ValueError, KeyError):
                    print(f"(unreadable line) {line}", flush=True)
            time.sleep(POLL_SECONDS)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
