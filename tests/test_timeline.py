"""What the live page shows (gimp_viewer/timeline.py), worked out from log events."""

from pathlib import Path

from fake_events import agent_phase, agent_round, line_of, tool_call, tools_listed

from gimp_mcp.activity import pictures_folder
from gimp_viewer.timeline import (
    Picture,
    Timeline,
    ToolUse,
    duration_text,
    failed_calls,
    from_processes,
    latest_picture,
    now_doing,
    picture_before,
    processes,
    tool_usage,
)

SERVER, AGENT = 101, 202


def by(pid: int, event: dict) -> dict:
    """The same event, as if another process wrote it."""
    return {**event, "pid": pid}


def test_the_timeline_reads_new_events_only(tmp_path: Path):
    log = tmp_path / "activity.jsonl"
    log.write_text(line_of(tool_call("first")) + "not an event\n", encoding="utf-8")
    timeline = Timeline(log)

    assert timeline.refresh() == 1  # earlier events count too: the page shows them
    assert timeline.unreadable == 1
    with log.open("a", encoding="utf-8") as file:
        file.write(line_of(tool_call("second")))
    assert timeline.refresh() == 1
    assert [event["tool"] for event in timeline.events] == ["first", "second"]
    assert timeline.picture_path("a.png") == pictures_folder(log) / "a.png"


def test_processes_are_named_by_what_they_wrote():
    events = [
        by(SERVER, tools_listed("ping_gimp", "get_preview")),
        by(AGENT, agent_phase("drawing")),
        by(SERVER, tool_call()),
        by(303, tool_call()),  # a server whose tool list came before the log started
    ]

    assert [process.label for process in processes(events)] == [
        f"MCP server, 2 tools (pid {SERVER})",
        f"gimp-agent (pid {AGENT})",
        "MCP server (pid 303)",
    ]
    assert from_processes(events, {AGENT}) == [events[1]]
    assert from_processes(events, None) == events


def test_every_offered_tool_is_listed_most_used_first():
    events = [
        tools_listed("ping_gimp", "draw_shape", "fill"),
        tool_call("draw_shape"),
        tool_call("draw_shape", ok=False, error_type="InvalidArgument"),
        tool_call("ping_gimp"),
        tool_call("execute_python"),  # called, though no tool list was seen
    ]

    assert tool_usage(events) == [
        ToolUse("draw_shape", calls=2, failed=1),
        ToolUse("ping_gimp", calls=1, failed=0),
        ToolUse("execute_python", calls=1, failed=0),
        ToolUse("fill", calls=0, failed=0),  # available, never used
    ]
    assert failed_calls(events) == 1


def test_now_doing_follows_the_newest_agent_line():
    assert now_doing([]) is None
    assert now_doing([agent_phase("drawing", 2)]) == "Round 2/3: drawing"
    judging = [agent_phase("drawing", 2), tool_call("draw_shape"), agent_phase("judging", 2)]
    assert now_doing(judging) == "Round 2/3: judging"
    assert now_doing([*judging, agent_round(round=2)]) is None  # that round is done


def test_the_latest_picture_and_the_one_a_round_was_judged_on():
    first = tool_call("draw_shape", picture=True, picture_file="a.png")
    preview = tool_call("get_preview", picture=True, picture_file="b.png")
    events = [first, preview, agent_round(), tool_call("ping_gimp")]

    latest = latest_picture(events)
    assert latest is not None and latest.file == "b.png"
    assert latest.caption.startswith("get_preview at ")
    judged = picture_before(events, 2)  # the round's line is events[2]
    assert isinstance(judged, Picture) and judged.file == "b.png"
    assert picture_before(events, 0) is None
    assert latest_picture([tool_call()]) is None


def test_durations_read_well():
    assert duration_text(480) == "480 ms"
    assert duration_text(23_400) == "23.4 s"
