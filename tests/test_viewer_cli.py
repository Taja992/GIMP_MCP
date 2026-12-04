"""The gimp-viewer command (gimp_viewer/cli.py): the Streamlit command line and its theme."""

import colorsys
import sys

import pytest

from gimp_mcp.config import ACTIVITY_LOG_SETTING
from gimp_viewer import cli

# Purple and violet hues on the color wheel, in degrees (blue ends near 250).
PURPLE_HUES = range(255, 330)


def test_the_command_runs_the_page_with_our_theme():
    command = cli.streamlit_command()

    assert command[:5] == [sys.executable, "-m", "streamlit", "run", str(cli.PAGE)]
    assert "--theme.primaryColor=#2f5d8a" in command
    assert "--browser.gatherUsageStats=false" in command
    assert cli.PAGE.exists()


def hue_and_saturation(hex_color: str) -> tuple[float, float]:
    red, green, blue = (int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5))
    hue, _, saturation = colorsys.rgb_to_hls(red, green, blue)
    return hue * 360, saturation


def test_the_theme_has_no_purple():
    """Guard: the owner asked for no purple anywhere in the page's colors."""
    colors = [value for value in cli.THEME.values() if value.startswith("#")]
    for color in colors:
        hue, saturation = hue_and_saturation(color)
        assert saturation < 0.1 or round(hue) not in PURPLE_HUES, color


def test_the_purple_guard_fires():
    hue, saturation = hue_and_saturation("#7c3aed")  # a violet
    assert saturation >= 0.1 and round(hue) in PURPLE_HUES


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
