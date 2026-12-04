"""The Eval runs tab: a saved gimp-agent --eval run, case by case, with every picture.

page.py runs this file when the tab is open. All decisions are in runs.py and the
eval modules it reuses; this file only draws.
"""

from pathlib import Path

import streamlit as st

import gimp_agent.eval_results as eval_results  # module, not names: tests point RESULTS_FOLDER elsewhere
from gimp_agent.eval_report import score, token_text, tool_call_list, verdict_word
from gimp_agent.eval_results import ResultsError, SavedCase, SavedRound, load_results
from gimp_viewer.runs import (
    RunChoice,
    case_label,
    run_choices,
    summary_rows,
    total_seconds,
    total_tokens,
)


def show_file_picture(folder: Path, name: str | None, caption: str) -> None:
    """A picture from the run folder, or a note when there's none."""
    if name is None or not (folder / name).exists():
        st.caption(f"{caption}: none")
        return
    st.image(str(folder / name), caption=caption)


def show_round(folder: Path, round_: SavedRound) -> None:
    """One round: the picture the judge saw beside what the drawer did and the judge said."""
    with st.container(border=True):
        title, verdict = st.columns([4, 1])
        title.markdown(f"**Round {round_.number}**")
        with verdict:
            if round_.passed:
                st.badge("PASS", icon=":material/check:", color="green")
            else:
                st.badge("FAIL", icon=":material/close:", color="red")
        picture, details = st.columns([1, 2])
        with picture:
            show_file_picture(folder, round_.picture, f"round {round_.number}")
        with details:
            st.markdown(f"**Drawer:** {round_.note}")
            st.markdown(f"**Tool calls:** {tool_call_list(round_)}")
            if round_.description is not None:
                st.markdown(f"**Judge saw:** {round_.description}")
            for difference in round_.differences:
                st.markdown(f"- Differs: {difference}")
            for name, reason in round_.failed.items():
                st.markdown(f"- **{name}** failed: {reason}")
            st.caption(
                f"{round_.seconds:.0f} s · drawer {token_text(round_.draw_tokens)} · "
                f"judge {token_text(round_.judge_tokens)}"
            )


def show_case(folder: Path, case: SavedCase) -> None:
    """One case, closed until clicked: request, pictures, every round, the checks."""
    icon = ":material/check_circle:" if case.checks_passed else ":material/cancel:"
    with st.expander(case_label(case), icon=icon, key=f"case-{case.name}"):
        st.markdown(f"**Request:** {case.request}")
        if not case.possible:
            st.caption("This request can't be done fully: a right judge fails it.")
        if case.stopped:
            st.warning(f"Stopped early: {case.stopped}")
        pictures = [(case.final_picture, "final image (full size, checked)")]
        if case.source_picture:
            pictures.insert(0, (case.source_picture, "input"))
        for column, (name, caption) in zip(st.columns(3), pictures, strict=False):  # from the left
            with column:
                show_file_picture(folder, name, caption)
        for round_ in case.rounds:
            show_round(folder, round_)
        st.markdown("**Deterministic checks**")
        rows = [
            {"Result": verdict_word(check.passed), "Check": check.name, "Measured": check.reason}
            for check in case.checks
        ]
        st.dataframe(rows, hide_index=True)


def main() -> None:
    """The tab: pick a run, its totals and summary table, then each case."""
    st.title("Eval runs")
    choices = run_choices(eval_results.RESULTS_FOLDER)
    if not choices:
        st.info(
            "No eval runs yet. Run `uv run --extra agent gimp-agent --eval` "
            f"(results go to {eval_results.RESULTS_FOLDER})."
        )
        return
    choice: RunChoice = st.selectbox("Run", choices, format_func=lambda run: run.label)
    try:
        results = load_results(choice.folder)
    except ResultsError as error:
        st.error(str(error))
        return
    run, cases = results.run, results.cases
    thinking = "on" if run.thinking else "off"
    st.caption(
        f"Drawer {run.drawer} · judge {run.judge} · up to {run.max_rounds} rounds · "
        f"thinking {thinking} · {choice.folder}"
    )

    total = score(cases)
    checks, judge, seconds, tokens = st.columns(4)
    checks.metric("Checks passed", f"{total.checks_passed}/{total.cases}", border=True)
    judge.metric(
        "Judge right",
        f"{total.judge_right}/{total.cases}",
        help=f"Too kind {total.too_kind}, too strict {total.too_strict}",
        border=True,
    )
    seconds.metric("Time", f"{total_seconds(cases) / 60:.1f} min", border=True)
    tokens.metric("Tokens", f"{total_tokens(cases):,}", border=True)
    st.dataframe(summary_rows(cases), hide_index=True)

    st.subheader("Cases")
    for case in cases:
        show_case(choice.folder, case)


main()
