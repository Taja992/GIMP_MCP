"""The terminal activity viewer (experiments/watch_activity.py): every line kind.

Reading the file itself is tested in test_activity_reader.py (the shared reader).
"""

import pytest
from fake_events import agent_phase, agent_round, tool_call, tools_listed
from helpers import load_experiment
from mcp import Client

pytestmark = pytest.mark.anyio

viewer = load_experiment("watch_activity")


# --- one event -> readable lines ---


def test_a_good_tool_call_is_one_line():
    [shown] = viewer.format_event(tool_call())

    assert "ping_gimp" in shown and " ok " in shown and "12 ms" in shown
    assert "[picture]" not in shown


def test_a_picture_is_marked():
    [shown] = viewer.format_event(tool_call("get_preview", picture=True))

    assert "[picture]" in shown


def test_an_error_shows_its_type_and_message():
    event = tool_call(ok=False, error_type="PythonDisabled", error_message="Python is off")
    [shown] = viewer.format_event(event)

    assert "ERROR" in shown
    assert "PythonDisabled: Python is off" in shown


def test_a_message_over_several_lines_stays_on_one():
    # The SDK's argument errors span lines (found in the live run).
    message = "1 validation error\nmax_size\n  Input should be >= 64"
    event = tool_call(ok=False, error_type="ToolError", error_message=message)

    [shown] = viewer.format_event(event)

    assert "\n" not in shown
    assert "ToolError: 1 validation error max_size Input should be >= 64" in shown


def test_lines_written_before_error_messages_were_logged_still_show():
    event = tool_call(ok=False, error_type="NoImage")
    del event["error_message"]  # an older log line

    [shown] = viewer.format_event(event)

    assert "NoImage" in shown


def test_tool_columns_line_up_for_long_names():
    short, long = (viewer.format_event(tool_call(t))[0] for t in ("ping_gimp", "generate_map_set"))

    assert short.index(" ok ") == long.index(" ok ")


async def test_the_tool_column_fits_every_tool_name(mcp_client: Client):
    names = [tool.name for tool in (await mcp_client.list_tools()).tools]

    assert max(map(len, names)) <= viewer.TOOL_COLUMN


def test_a_passed_round_shows_what_the_judge_saw():
    event = agent_round(passed=True, failed={}, description="a red circle", differences=[])
    shown = viewer.format_event(event)

    assert "round 1/3" in shown[0] and "PASS" in shown[0]
    assert shown[1].strip() == "sees: a red circle"
    assert shown[-1].strip() == "drawer: Drew it.  (image 1, 23.4 s)"


def test_a_failed_round_shows_reasons_and_differences():
    event = agent_round(
        passed=False,
        failed={"layout": "not centered"},
        description="a circle in a corner",
        differences=["the circle is not in the middle", "too small"],
        image_id=4,
    )
    shown = viewer.format_event(event)

    assert "FAIL   layout: not centered" in shown[0]
    assert [s.strip() for s in shown[2:4]] == [
        "differs: the circle is not in the middle",
        "differs: too small",
    ]
    assert "(image 4, 23.4 s)" in shown[-1]


def test_a_round_without_a_picture_says_so():
    event = agent_round(passed=False, failed={"brief": "No image is open."}, image_id=None)
    shown = viewer.format_event(event)

    assert len(shown) == 2  # no description, no differences
    assert "(no picture, 23.4 s)" in shown[-1]


def test_a_phase_says_what_gimp_agent_starts():
    [shown] = viewer.format_event(agent_phase("judging", 2))

    assert "round 2/3" in shown and shown.endswith("judging...")


def test_a_tool_list_shows_how_many_tools():
    [shown] = viewer.format_event(tools_listed("ping_gimp", "get_preview"))

    assert "tools listed" in shown and shown.endswith("2 tools")


def test_a_line_that_isnt_an_event_is_shown_as_it_is():
    assert viewer.readable("not json") == ["(unreadable line) not json"]
    assert viewer.readable("5") == ["(unreadable line) 5"]
    assert viewer.readable('{"event": "tool_call"}') == ['(unreadable line) {"event": "tool_call"}']
