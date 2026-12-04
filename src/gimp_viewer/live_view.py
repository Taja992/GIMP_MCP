"""The Live tab: what the MCP server and gimp-agent are doing, as it happens.

page.py runs this file top to bottom when the tab is open. The part inside `live()`
is a fragment that Streamlit reruns every second on its own, like a UI timer: it
reads the new log lines and redraws. All decisions are in timeline.py; this file
only draws.
"""

from pathlib import Path

import streamlit as st

# Modules, not names: the page tests swap in a fake runner and fixed readiness.
import gimp_viewer.agent_runner as agent_runner
import gimp_viewer.readiness as readiness
from gimp_mcp.activity_reader import error_text
from gimp_mcp.bridge_client import JsonDict
from gimp_mcp.config import ACTIVITY_LOG_SETTING, log_path_from_env
from gimp_viewer.agent_runner import AgentRunner, RunBusyError, RunState
from gimp_viewer.markup import Tone, badge, chip
from gimp_viewer.readiness import Fit, Readiness, gpu_text, need_text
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

BOX_REFRESH_SECONDS = 2  # the run's state and output
READINESS_SECONDS = 10  # .env, Ollama and the GPU are asked at most this often
EXAMPLE_REQUEST = "a red circle in the middle of a white 512x512 image"
FIT_BADGES = {
    Fit.FITS: badge("fits", Tone.GOOD),
    Fit.TIGHT: badge("may not fit: part runs on the CPU, slower", Tone.WARNING),
    Fit.UNKNOWN: "",
}
RUN_BADGES = {
    RunState.RUNNING: badge("running", Tone.NEUTRAL),
    RunState.PASSED: badge("done: passed", Tone.GOOD),
    RunState.FAILED: badge("done: not passed or stopped", Tone.BAD),
}


@st.cache_resource
def shared_runner(log_path: Path) -> AgentRunner:
    """The page server's one gimp-agent runner, shared by every browser tab."""
    return agent_runner.AgentRunner(log_path=log_path)


@st.cache_data(ttl=READINESS_SECONDS, show_spinner=False)
def current_readiness() -> Readiness:
    """Which models, set up or not, and the GPU; asked again after READINESS_SECONDS."""
    return readiness.check_readiness()


def show_readiness(ready: Readiness) -> None:
    """The models from .env, the GPU memory, and whether they fit."""
    if ready.models:
        st.caption(f"Models (from .env): {' · '.join(chip(model) for model in ready.models)}")
    st.caption(f"{gpu_text(ready.gpu)} · gimp-agent {need_text(ready)} {FIT_BADGES[ready.fit]}")
    if ready.problem:
        st.warning(ready.problem)


def show_run(runner: AgentRunner) -> None:
    """The latest run: its state, a Stop button while it runs, and what it printed."""
    status = runner.status()
    if status.state is RunState.NONE:
        return
    with st.container(horizontal=True, vertical_alignment="center"):
        st.markdown(f"{RUN_BADGES[status.state]} {status.request}")
        if status.state is RunState.RUNNING:
            st.button("Stop", icon=":material/stop:", on_click=runner.stop, key="agent-stop")
    with st.expander("What gimp-agent printed", icon=":material/terminal:", key="agent-output"):
        st.code(status.output or "(nothing yet)", language=None)


@st.fragment(run_every=BOX_REFRESH_SECONDS)
def agent_box(log_path: Path) -> None:
    """Type a request and start gimp-agent; its steps then show in the play-by-play."""
    runner, ready = shared_runner(log_path), current_readiness()
    with st.container(border=True):
        st.markdown("**Ask gimp-agent** · draws in GIMP, then judges and fixes its picture")
        show_readiness(ready)
        with st.form("agent-request", border=False, enter_to_submit=True):
            request = st.text_input("What should it draw?", placeholder=EXAMPLE_REQUEST)
            busy = runner.is_running()
            draw = st.form_submit_button(
                "Draw it",
                icon=":material/brush:",
                type="primary",
                disabled=busy or ready.problem is not None,
            )
        if draw and request.strip():
            try:
                runner.start(request.strip())
            except RunBusyError as error:
                st.warning(str(error))
            else:
                st.rerun(scope="fragment")  # show it running and grey out Draw it now
        show_run(runner)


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
    """The tab: title, then the live part (or why there's nothing to show)."""
    st.title("Live activity")
    path = log_path_from_env()
    if path is None:
        st.warning(f"The activity log is off ({ACTIVITY_LOG_SETTING}=off): nothing to show.")
        return
    st.caption(f"Following {path}")
    agent_box(path)
    if "timeline" not in st.session_state:  # one per browser tab, kept between reruns
        st.session_state.timeline = Timeline(path)
    live(st.session_state.timeline)


main()
