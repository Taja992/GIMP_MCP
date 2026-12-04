"""Following the activity log (gimp_mcp/activity_reader.py): a log that grows, rolls over,
or holds a half-written line."""

import json
from pathlib import Path

from fake_events import line_of, tool_call

from gimp_mcp.activity_reader import (
    Position,
    parse_event,
    read_new_lines,
    rotated,
    start_position,
)


def start(path: Path) -> Position:
    """The position a viewer starts from when the file already exists (its end)."""
    return start_position(path, from_the_start=False)


def test_reading_starts_at_the_end_or_the_start(tmp_path: Path):
    log = tmp_path / "activity.jsonl"
    log.write_text(line_of(tool_call("earlier")), encoding="utf-8")

    assert read_new_lines(log, start(log))[0] == []  # only what comes next
    [line] = read_new_lines(log, start_position(log, from_the_start=True))[0]  # earlier too
    assert json.loads(line)["tool"] == "earlier"


def test_only_event_lines_are_events():
    assert parse_event(line_of(tool_call())) is not None
    assert parse_event("not json") is None
    assert parse_event("5") is None  # JSON, but not an event
    assert parse_event('{"tool": "x"}') is None  # no "event" field


def test_a_missing_file_gives_nothing_until_it_appears(tmp_path: Path):
    log = tmp_path / "activity.jsonl"
    lines, position = read_new_lines(log, Position(None, 0))
    assert lines == []

    log.write_text(line_of(tool_call()), encoding="utf-8")
    lines, position = read_new_lines(log, position)
    assert len(lines) == 1


def test_an_empty_file_gives_nothing(tmp_path: Path):
    log = tmp_path / "activity.jsonl"
    log.touch()

    assert read_new_lines(log, start(log))[0] == []


def test_only_new_lines_are_read(tmp_path: Path):
    log = tmp_path / "activity.jsonl"
    log.write_text(line_of(tool_call("old")), encoding="utf-8")
    position = start(log)
    with log.open("a", encoding="utf-8") as file:
        file.write(line_of(tool_call("new")))

    lines, position = read_new_lines(log, position)

    assert [json.loads(line)["tool"] for line in lines] == ["new"]
    assert read_new_lines(log, position)[0] == []


def test_a_half_written_line_waits_for_its_end(tmp_path: Path):
    log = tmp_path / "activity.jsonl"
    log.touch()
    position = start(log)
    whole = line_of(tool_call())
    log.write_text(whole[:20], encoding="utf-8")

    lines, position = read_new_lines(log, position)
    assert lines == []

    log.write_text(whole, encoding="utf-8")
    lines, _ = read_new_lines(log, position)
    assert lines == [whole.strip()]


def test_a_broken_byte_does_not_stop_the_viewer(tmp_path: Path):
    log = tmp_path / "activity.jsonl"
    log.touch()
    position = start(log)
    log.write_bytes(b'{"bad": "\xff"}\n')

    [line] = read_new_lines(log, position)[0]

    assert "�" in line  # shown as a replacement character


def roll_over(log: Path) -> None:
    """What the server's RotatingFileHandler does: rename the full file, start a new one."""
    log.rename(rotated(log))
    log.touch()


def test_lines_written_just_before_a_rollover_are_not_lost(tmp_path: Path):
    log = tmp_path / "activity.jsonl"
    log.write_text(line_of(tool_call("seen")), encoding="utf-8")
    position = start(log)
    with log.open("a", encoding="utf-8") as file:
        file.write(line_of(tool_call("unread")))  # written, then the file rolls over
    roll_over(log)
    log.write_text(line_of(tool_call("new file")), encoding="utf-8")

    lines, _ = read_new_lines(log, position)

    assert [json.loads(line)["tool"] for line in lines] == ["unread", "new file"]


def test_a_new_file_already_bigger_than_the_old_position_is_read_from_its_start(tmp_path: Path):
    # Only comparing sizes missed this: the new file looked like the old one, grown.
    log = tmp_path / "activity.jsonl"
    log.write_text(line_of(tool_call("old")), encoding="utf-8")
    position = start(log)
    roll_over(log)
    log.write_text("".join(line_of(tool_call(f"new {n}")) for n in range(5)), encoding="utf-8")

    lines, _ = read_new_lines(log, position)

    assert [json.loads(line)["tool"] for line in lines] == [f"new {n}" for n in range(5)]
