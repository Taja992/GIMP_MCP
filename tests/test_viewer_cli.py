"""The gimp-viewer command (gimp_viewer/cli.py): the Streamlit command line and its theme."""

import sys

import pytest

from gimp_mcp.config import ACTIVITY_LOG_SETTING
from gimp_viewer import cli
from gimp_viewer.theme import DARK, LIGHT


def test_the_command_runs_the_page_with_our_theme():
    command = cli.streamlit_command()

    assert command[:5] == [sys.executable, "-m", "streamlit", "run", str(cli.PAGE)]
    assert f"--theme.dark.primaryColor={DARK.primary_color}" in command
    assert f"--theme.light.primaryColor={LIGHT.primary_color}" in command
    assert "--browser.gatherUsageStats=false" in command
    assert cli.PAGE.exists()


def test_the_page_is_only_reachable_from_this_computer():
    """Guard: like the bridge, the page (log, pictures) never listens on the network."""
    assert "--server.address=localhost" in cli.streamlit_command()


def test_without_streamlit_it_says_how_to_run_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    monkeypatch.setattr(cli.importlib.util, "find_spec", lambda name: None)

    assert cli.main() == 1
    assert "uv run --extra viewer gimp-viewer" in capsys.readouterr().out


def test_with_the_log_off_there_is_nothing_to_show(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    monkeypatch.setenv(ACTIVITY_LOG_SETTING, "off")

    assert cli.main() == 1
    assert "activity log is off" in capsys.readouterr().out
