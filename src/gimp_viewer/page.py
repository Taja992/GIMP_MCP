"""The live page: what the MCP server and gimp-agent are doing, as it happens.

Streamlit runs this file top to bottom on every change (gimp-viewer starts it). The
part inside `live()` is a fragment that Streamlit reruns every second on its own,
like a UI timer: it reads the new log lines and redraws. All decisions are in
timeline.py; this file only draws.
"""

import streamlit as st

from gimp_mcp.activity_reader import error_text
from gimp_mcp.bridge_client import JsonDict
from gimp_mcp.config import ACTIVITY_LOG_SETTING, log_path_from_env
from gimp_viewer.timeline import (
    Picture,
    Timeline,
    clock,
    duration_text,
    failed_calls,
    from_processes,
    latest_picture,
    now_doing,
    picture_before,
    picture_of,
    processes,
    tool_usage,
)

REFRESH_SECONDS = 1
MAX_SHOWN = 150  # newest events in the play-by-play; older ones stay in the log file
EVERY_PROCESS = "Every process"


def show_picture(timeline: Timeline, picture: Picture | None) -> None:
    """A saved picture, or a note when there's none (or it was deleted to save space)."""
    if picture is None:
        st.caption("No picture yet.")
        return
    path = timeline.picture_path(picture.file)
    if not path.exists():
        st.caption(f"The picture from {picture.caption} was deleted (only the newest are kept).")
        return
    st.image(str(path), caption=picture.caption)


def show_tool_call(timeline: Timeline, index: int, event: JsonDict) -> None:
    """One tool call: a line that opens to its arguments, error and picture."""
    picture = picture_of(event)
    parts = [clock(event), event.get("tool", "?"), duration_text(event.get("duration_ms", 0))]
    if picture:
        parts.append("picture")
    if not event.get("ok"):
        parts.append(":red[**failed**]")  # Streamlit's colored text: failures stand out
    icon = ":material/check_circle:" if event.get("ok") else ":material/error:"
    with st.expander("  ·  ".join(parts), icon=icon, key=f"event-{index}"):
        if error := error_text(event):
            st.error(error)
        st.caption("Arguments")
        st.json(event.get("args", {}), expanded=True)
        if picture:
            show_picture(timeline, picture)


def show_round(timeline: Timeline, events: list[JsonDict], index: int) -> None:
    """One gimp-agent round: verdict, what the judge saw, what differs, failed checks."""
    event = events[index]
    with st.container(border=True):
        title, verdict = st.columns([4, 1])
        title.markdown(f"**Round {event['round']} of {event['max_rounds']}** · {clock(event)}")
        with verdict:
            if event.get("passed"):
                st.badge("PASS", icon=":material/check:", color="green")
            else:
                st.badge("FAIL", icon=":material/close:", color="red")
        if event.get("description"):
            st.markdown(f"**Judge sees:** {event['description']}")
        for difference in event.get("differences") or []:
            st.markdown(f"- Differs: {difference}")
        for name, reason in (event.get("failed") or {}).items():
            st.markdown(f"- **{name}** failed: {reason}")
        where = f"image {event['image_id']}" if event.get("image_id") is not None else "no picture"
        seconds = duration_text(event.get("duration_ms", 0))
        st.caption(f"Drawer: {event.get('note', '')} ({where}, {seconds})")
        with st.expander("Picture the judge saw", key=f"round-picture-{index}"):
            show_picture(timeline, picture_before(events, index))


def show_event(timeline: Timeline, events: list[JsonDict], index: int) -> None:
    """One line of the play-by-play, drawn by its kind."""
    event = events[index]
    match event["event"]:
        case "tool_call":
            show_tool_call(timeline, index, event)
        case "agent_round":
            show_round(timeline, events, index)
        case "agent_phase":
            doing = f"round {event['round']}/{event['max_rounds']}: {event['phase']}..."
            st.caption(f":material/hourglass_top: {clock(event)} · gimp-agent {doing}")
        case "tools_listed":
            count = len(event.get("tools", []))
            st.caption(f":material/link: {clock(event)} · an app connected: {count} tools offered")
        case _:
            st.caption(f"{clock(event)} · {event['event']}")


def show_tools(events: list[JsonDict]) -> None:
    """Every available tool: the used ones with their counts, then the unused ones in gray."""
    usage = tool_usage(events)
    used = [use for use in usage if use.calls]
    unused = [use.name for use in usage if not use.calls]
    st.subheader("Tools")
    st.caption(f"{len(usage)} available · {len(used)} used")
    if used:
        rows = [{"Tool": use.name, "Calls": use.calls, "Failed": use.failed} for use in used]
        most = max(use.calls for use in used)
        calls = st.column_config.ProgressColumn("Calls", format="%d", min_value=0, max_value=most)
        st.dataframe(rows, hide_index=True, column_config={"Calls": calls})
    if unused:
        st.caption("Not used yet")
        st.caption(", ".join(unused))


@st.fragment(run_every=REFRESH_SECONDS)
def live(timeline: Timeline) -> None:
    """Read new log lines and redraw everything below the title, every second."""
    timeline.refresh()
    everyone = processes(timeline.events)
    labels = {process.label: process.pid for process in everyone}
    status, count, errors, last, which = st.columns([3, 1, 1, 1.4, 2], vertical_alignment="center")
    chosen = which.selectbox("Show", [EVERY_PROCESS, *labels], key="process")
    pids = None if chosen not in labels else {labels[chosen]}
    events = from_processes(timeline.events, pids)

    calls = [event for event in events if event["event"] == "tool_call"]
    status.metric("Now", now_doing(events) or "Idle", border=True)
    count.metric("Tool calls", len(calls), border=True)
    errors.metric("Failed", failed_calls(events), border=True)
    last.metric("Last event", clock(events[-1]) if events else "-", border=True)

    # The play-by-play is the main view; the picture and the tools sit beside it.
    feed, side = st.columns([3, 2], gap="large")
    with feed:
        st.subheader("Play-by-play")
        if not events:
            st.info("Waiting for activity: use GIMP from an app or run gimp-agent.")
        first = max(0, len(events) - MAX_SHOWN)
        for index in reversed(range(first, len(events))):  # newest on top
            show_event(timeline, events, index)
    with side:
        with st.expander("Latest picture", expanded=True, icon=":material/image:", key="latest"):
            show_picture(timeline, latest_picture(events))
        show_tools(events)


def main() -> None:
    """The page: title, then the live part (or why there's nothing to show)."""
    st.set_page_config(page_title="GIMP MCP live", page_icon=":material/monitoring:", layout="wide")
    st.title("GIMP MCP · live activity")
    path = log_path_from_env()
    if path is None:
        st.warning(f"The activity log is off ({ACTIVITY_LOG_SETTING}=off): nothing to show.")
        return
    st.caption(f"Following {path}")
    if "timeline" not in st.session_state:  # one per browser tab, kept between reruns
        st.session_state.timeline = Timeline(path)
    live(st.session_state.timeline)


main()
