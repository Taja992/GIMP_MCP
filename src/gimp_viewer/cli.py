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
from gimp_viewer.theme import theme_options

PAGE = Path(__file__).with_name("page.py")

NO_VIEWER_EXTRA = """\
The live page needs the optional viewer packages (Streamlit). Run it with:
    uv run --extra viewer gimp-viewer"""


def streamlit_command(page: Path = PAGE) -> list[str]:
    """The command line that runs the page: our Python, Streamlit, the theme.

    The theme goes on the command line, so the page looks the same from any folder
    (Streamlit reads .streamlit/config.toml only from the current folder).
    """
    theme = [f"--{name}={value}" for name, value in theme_options().items()]
    no_usage_stats = "--browser.gatherUsageStats=false"  # Streamlit sends usage data unless told
    viewer_only = "--client.toolbarMode=viewer"  # no "Deploy" button or developer menu
    this_computer_only = "--server.address=localhost"  # like the bridge: not on the network
    return [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        str(page),
        no_usage_stats,
        viewer_only,
        this_computer_only,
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
