"""The live page (gimp_viewer/page.py), run by Streamlit's own test runner: no browser.

AppTest runs the page script like `streamlit run` would and lets the test read what
it drew (titles, metrics, expanders), like bUnit for Blazor components.
"""

from pathlib import Path

import pytest
from fake_events import agent_phase, agent_round, line_of, tool_call, tools_listed
from helpers import red_circle
from streamlit.testing.v1 import AppTest

from gimp_mcp.activity import pictures_folder
from gimp_mcp.config import ACTIVITY_LOG_SETTING
from gimp_viewer.cli import PAGE


def write_log(log: Path, *events: dict) -> None:
    log.write_text("".join(line_of(event) for event in events), encoding="utf-8")


def run_page() -> AppTest:
    page = AppTest.from_file(str(PAGE), default_timeout=30)
    page.run()
    assert not page.exception, page.exception
    return page


def test_the_page_shows_calls_rounds_tools_and_the_picture(activity_log: Path):
    pictures_folder(activity_log).mkdir()
    red_circle().save(pictures_folder(activity_log) / "a.png")
    write_log(
        activity_log,
        tools_listed("ping_gimp", "draw_shape", "fill"),
        tool_call("draw_shape", picture=True, picture_file="a.png"),
        tool_call("fill", ok=False, error_type="InvalidArgument", error_message="no color"),
        agent_round(passed=False, failed={"layout": "not centered"}, description="a circle"),
        agent_phase("judging", 2),
    )

    page = run_page()

    metrics = {metric.label: metric.value for metric in page.metric}
    assert metrics["Now"] == "Round 2/3: judging"
    assert metrics["Tool calls"] == "2" and metrics["Failed"] == "1"
    labels = [expander.label for expander in page.expander]
    assert "Latest picture" in labels
    assert any("draw_shape" in label and "picture" in label for label in labels)
    assert any(error.value == "InvalidArgument: no color" for error in page.error)
    assert any("fill" in label and "failed" in label for label in labels)  # stands out in red
    texts = " ".join(markdown.value for markdown in page.markdown)
    assert "**Judge sees:** a circle" in texts and "**layout** failed: not centered" in texts
    captions = " ".join(caption.value for caption in page.caption)
    assert "3 available · 2 used" in captions and "gimp-agent round 2/3: judging" in captions


def test_an_empty_log_says_it_is_waiting(activity_log: Path):
    page = run_page()

    assert "Waiting for activity" in page.info[0].value
    assert {metric.label: metric.value for metric in page.metric}["Now"] == "Idle"


def test_the_page_says_when_the_log_is_off(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(ACTIVITY_LOG_SETTING, "off")

    page = run_page()

    assert "activity log is off" in page.warning[0].value
