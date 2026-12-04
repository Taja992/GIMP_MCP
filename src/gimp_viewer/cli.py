"""The gimp-viewer command: starts the live page in Streamlit and opens it in the browser.

    uv run --extra viewer gimp-viewer

Streamlit runs a page as a script (`streamlit run page.py`), so this command only
builds that command line, with our theme, and runs it. Like `dotnet run` for a
Blazor app: one command, a local web server, a browser tab.
"""

import importlib.util
import subprocess
import sys
from pathlib import Path

from gimp_mcp.config import ACTIVITY_LOG_SETTING, log_path_from_env

PAGE = Path(__file__).with_name("page.py")

# Light and neutral with a slate-blue accent; no purple (owner's choice). Passed as
# command-line options, so the page looks the same from any folder (Streamlit's
# .streamlit/config.toml is only read from the current folder).
THEME = {
    "base": "light",
    "primaryColor": "#2f5d8a",  # slate blue: buttons, links, selected items
    "backgroundColor": "#ffffff",
    "secondaryBackgroundColor": "#f2f4f7",  # sidebar, code, expander headers
    "textColor": "#1f2933",
}

NO_VIEWER_EXTRA = """\
The live page needs the optional viewer packages (Streamlit). Run it with:
    uv run --extra viewer gimp-viewer"""


def streamlit_command(page: Path = PAGE) -> list[str]:
    """The command line that runs the page: our Python, Streamlit, the theme."""
    theme = [f"--theme.{name}={value}" for name, value in THEME.items()]
    no_usage_stats = "--browser.gatherUsageStats=false"  # Streamlit sends usage data unless told
    viewer_only = "--client.toolbarMode=viewer"  # no "Deploy" button or developer menu
    return [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        str(page),
        no_usage_stats,
        viewer_only,
        *theme,
    ]


def main() -> int:
    """Start the page; returns the exit code."""
    if importlib.util.find_spec("streamlit") is None:
        print(NO_VIEWER_EXTRA)
        return 1
    path = log_path_from_env()  # the file the server writes (same setting, same default)
    if path is None:
        print(f"The activity log is off ({ACTIVITY_LOG_SETTING}=off): there is nothing to show.")
        return 1
    print(f"Showing {path} (Ctrl+C to stop)")
    try:
        return subprocess.call(streamlit_command())
    except KeyboardInterrupt:
        return 0
