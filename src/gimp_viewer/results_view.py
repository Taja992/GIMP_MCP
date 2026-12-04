"""The Eval runs tab: a saved gimp-agent --eval run, case by case, with every picture.

page.py runs this file when the tab is open. All decisions are in runs.py and the
eval modules it reuses; this file only draws, with Streamlit's own parts, so the
theme (theme.py) colors everything in dark and light.
"""

from collections.abc import Sequence
from pathlib import Path

import streamlit as st

import gimp_agent.eval_results as eval_results  # module, not names: tests point RESULTS_FOLDER elsewhere
from gimp_agent.eval_report import token_text
from gimp_agent.eval_results import ResultsError, SavedCase, SavedRound, load_results
from gimp_viewer.runs import (
    CaseFilter,
    Kpi,
    RunChoice,
    Setting,
    case_label,
    check_rows,
    filter_label,
    kpis,
    picture_size,
    run_choices,
    run_settings,
    shown_cases,
    summary_rows,
    tool_call_chips,
    verdict_badge,
)


def show_settings(settings: Sequence[Setting]) -> None:
    """The run's setup as one bordered bar of small labeled values."""
    with st.container(border=True, horizontal=True, gap="large"):
        for setting in settings:
            with st.container(gap=None, width="content"):
                st.caption(setting.label)
                st.markdown(setting.value)


def show_kpis(cards: Sequence[Kpi]) -> None:
    """The run's headline numbers as a row of cards."""
    for column, card in zip(st.columns(len(cards)), cards, strict=True):
        with column, st.container(border=True, height="stretch"):
            st.metric(f":material/{card.icon}: {card.label}", card.value, help=card.help)
            st.caption(card.note)


def show_file_picture(folder: Path, name: str | None, label: str) -> None:
    """A picture from the run folder with its size, or a note when there's none."""
    path = folder / name if name else None
    if path is None or not path.exists():
        st.caption(f"{label}: no picture")
        return
    st.image(str(path), caption=f"{label} · {picture_size(path)}")


def show_round(folder: Path, round_: SavedRound) -> None:
    """One round as a card: the picture the judge saw beside what the drawer did and the judge said."""
    with st.container(border=True):
        with st.container(horizontal=True, vertical_alignment="center"):
            st.markdown(f"**Round {round_.number}** {verdict_badge(round_.passed)}")
            st.caption(
                f"{round_.seconds:.0f} s · drawer {token_text(round_.draw_tokens)} · "
                f"judge {token_text(round_.judge_tokens)}"
            )
        picture, details = st.columns([1, 2])
        with picture:
            show_file_picture(folder, round_.picture, f"round {round_.number}")
        with details:
            st.caption("Drawer")
            st.markdown(round_.note)
            st.caption("Tool calls")
            st.markdown(tool_call_chips(round_))
            if round_.description is not None:
                st.caption("Judge saw")
                st.markdown(round_.description)
            for difference in round_.differences:
                st.markdown(f"- Differs: {difference}")
            for name, reason in round_.failed.items():
                st.markdown(f"- **{name}** failed: {reason}")


def show_case(folder: Path, case: SavedCase) -> None:
    """One case, closed until clicked: request, pictures beside the rounds, the checks."""
    icon = ":material/check_circle:" if case.checks_passed else ":material/cancel:"
    with st.expander(case_label(case), icon=icon, key=f"case-{case.name}"):
        with st.container(border=True):
            st.markdown(f"**Request** · {case.request}")
        if not case.possible:
            st.caption("This request can't be done fully: a right judge fails it.")
        if case.stopped:
            st.warning(f"Stopped early: {case.stopped}")
        pictures, rounds = st.columns([1, 2])
        with pictures:
            if case.source_picture:
                show_file_picture(folder, case.source_picture, "input")
            show_file_picture(folder, case.final_picture, "final image (checked)")
        with rounds:
            for round_ in case.rounds:
                show_round(folder, round_)
        st.markdown("**Deterministic checks**")
        st.table(check_rows(case), border="horizontal", hide_index=True)


def show_cases(folder: Path, cases: Sequence[SavedCase]) -> None:
    """The cases heading with its filter buttons, then each case the filter lets through."""
    with st.container(horizontal=True, vertical_alignment="bottom"):
        st.subheader("Cases")
        choice = st.segmented_control(
            "Show",
            list(CaseFilter),
            default=CaseFilter.ALL,
            required=True,
            format_func=lambda option: filter_label(option, cases),
            label_visibility="collapsed",
            key="case-filter",
        )
    for case in shown_cases(cases, choice):
        show_case(folder, case)


def main() -> None:
    """The tab: pick a run, its setup, totals and summary table, then each case."""
    title, picker = st.columns([1, 1], vertical_alignment="bottom")
    title.title("Eval runs")
    choices = run_choices(eval_results.RESULTS_FOLDER)
    if not choices:
        st.info(
            "No eval runs yet. Run `uv run --extra agent gimp-agent --eval` "
            f"(results go to {eval_results.RESULTS_FOLDER})."
        )
        return
    choice: RunChoice = picker.selectbox("Run", choices, format_func=lambda run: run.label)
    try:
        results = load_results(choice.folder)
    except ResultsError as error:
        st.error(str(error))
        return
    show_settings(run_settings(results.run, choice.folder))
    show_kpis(kpis(results.cases))
    st.table(summary_rows(results.cases), border="horizontal", hide_index=True)
    show_cases(choice.folder, results.cases)


main()
