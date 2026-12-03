"""The activity viewer (experiments/watch_activity.py): every line kind, and reading a
log that grows, rolls over, or holds a half-written line."""

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest
from mcp import Client

from gimp_mcp.activity import new_event

pytestmark = pytest.mark.anyio

VIEWER_FILE = Path(__file__).parent.parent / "experiments" / "watch_activity.py"


def load_viewer() -> ModuleType:
    """Import the viewer from its file (experiments/ is a folder of scripts, not a package)."""
    spec = importlib.util.spec_from_file_location("watch_activity", VIEWER_FILE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


viewer = load_viewer()


def line_of(event: dict) -> str:
    return json.dumps(event) + "\n"


def tool_call(tool: str = "ping_gimp", **fields: object) -> dict:
    defaults = {"args": {}, "ok": True, "error_type": None, "error_message": None}
    return new_event("tool_call", tool=tool, **(defaults | {"duration_ms": 12} | fields))


def agent_round(**fields: object) -> dict:
    defaults = {
        "round": 1,
        "max_rounds": 3,
        "request": "a red circle",
        "note": "Drew it.",
        "image_id": 1,
    }
    return new_event("agent_round", **(defaults | {"duration_ms": 23_400} | fields))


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


def test_a_line_that_isnt_an_event_is_shown_as_it_is():
    assert viewer.readable("not json") == ["(unreadable line) not json"]
    assert viewer.readable("5") == ["(unreadable line) 5"]
    assert viewer.readable('{"event": "tool_call"}') == ['(unreadable line) {"event": "tool_call"}']


# --- reading the file ---


def start(path: Path):
    """The position main() starts from when the file already exists (its end)."""
    return viewer.Position(viewer.file_id(path), path.stat().st_size)


def test_a_missing_file_gives_nothing_until_it_appears(tmp_path: Path):
    log = tmp_path / "activity.jsonl"
    lines, position = viewer.read_new_lines(log, viewer.Position(None, 0))
    assert lines == []

    log.write_text(line_of(tool_call()), encoding="utf-8")
    lines, position = viewer.read_new_lines(log, position)
    assert len(lines) == 1


def test_an_empty_file_gives_nothing(tmp_path: Path):
    log = tmp_path / "activity.jsonl"
    log.touch()

    assert viewer.read_new_lines(log, start(log))[0] == []


def test_only_new_lines_are_read(tmp_path: Path):
    log = tmp_path / "activity.jsonl"
    log.write_text(line_of(tool_call("old")), encoding="utf-8")
    position = start(log)
    with log.open("a", encoding="utf-8") as file:
        file.write(line_of(tool_call("new")))

    lines, position = viewer.read_new_lines(log, position)

    assert [json.loads(line)["tool"] for line in lines] == ["new"]
    assert viewer.read_new_lines(log, position)[0] == []


def test_a_half_written_line_waits_for_its_end(tmp_path: Path):
    log = tmp_path / "activity.jsonl"
    log.touch()
    position = start(log)
    whole = line_of(tool_call())
    log.write_text(whole[:20], encoding="utf-8")

    lines, position = viewer.read_new_lines(log, position)
    assert lines == []

    log.write_text(whole, encoding="utf-8")
    lines, _ = viewer.read_new_lines(log, position)
    assert lines == [whole.strip()]


def test_a_broken_byte_does_not_stop_the_viewer(tmp_path: Path):
    log = tmp_path / "activity.jsonl"
    log.touch()
    position = start(log)
    log.write_bytes(b'{"bad": "\xff"}\n')

    [line] = viewer.read_new_lines(log, position)[0]

    assert "�" in line  # shown as a replacement character


def roll_over(log: Path) -> None:
    """What the server's RotatingFileHandler does: rename the full file, start a new one."""
    log.rename(viewer.rotated(log))
    log.touch()


def test_lines_written_just_before_a_rollover_are_not_lost(tmp_path: Path):
    log = tmp_path / "activity.jsonl"
    log.write_text(line_of(tool_call("seen")), encoding="utf-8")
    position = start(log)
    with log.open("a", encoding="utf-8") as file:
        file.write(line_of(tool_call("unread")))  # written, then the file rolls over
    roll_over(log)
    log.write_text(line_of(tool_call("new file")), encoding="utf-8")

    lines, _ = viewer.read_new_lines(log, position)

    assert [json.loads(line)["tool"] for line in lines] == ["unread", "new file"]


def test_a_new_file_already_bigger_than_the_old_position_is_read_from_its_start(tmp_path: Path):
    # Only comparing sizes missed this: the new file looked like the old one, grown.
    log = tmp_path / "activity.jsonl"
    log.write_text(line_of(tool_call("old")), encoding="utf-8")
    position = start(log)
    roll_over(log)
    log.write_text("".join(line_of(tool_call(f"new {n}")) for n in range(5)), encoding="utf-8")

    lines, _ = viewer.read_new_lines(log, position)

    assert [json.loads(line)["tool"] for line in lines] == [f"new {n}" for n in range(5)]
