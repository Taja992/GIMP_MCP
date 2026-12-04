"""What the Eval runs tab shows, from saved gimp-agent --eval results: no Streamlit in here.

Reads the run folders only through gimp_agent.eval_results (the saved format's own
reader) and words things with eval_report's helpers, so the tab, the terminal
scoreboard and use_cases.md can't disagree. results_view.py only draws.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from gimp_agent.eval_report import checks_count, score, verdict_word
from gimp_agent.eval_results import ResultsError, SavedCase, load_results, run_folders


@dataclass(frozen=True)
class RunChoice:
    """One run folder in the run picker, with the words shown for it."""

    folder: Path
    label: str  # e.g. "2026-12-04 14:39 · 2 cases · checks 1/2"


def run_choices(root: Path) -> list[RunChoice]:
    """Every run under `root`, newest first; a folder that can't be read still shows, marked."""
    choices = []
    for folder in run_folders(root):
        try:
            results = load_results(folder)
        except ResultsError:
            choices.append(RunChoice(folder, f"{folder.name} (can't be read)"))
            continue
        total = score(results.cases)
        label = f"{results.run.started} · {total.cases} cases · checks {total.checks_passed}/{total.cases}"
        choices.append(RunChoice(folder, label))
    return choices


def summary_rows(cases: Sequence[SavedCase]) -> list[dict[str, object]]:
    """One table row per case: the same columns as use_cases.md's summary table."""
    return [
        {
            "Case": case.name,
            "Judge": verdict_word(case.judge_passed),
            "Checks": checks_count(case),
            "Judge was": case.judge_was,
            "Rounds": len(case.rounds),
            "Time (s)": round(case.seconds),
            "Tokens": case.tokens,
        }
        for case in cases
    ]


def case_label(case: SavedCase) -> str:
    """A case's one-line heading: name, the judge's verdict, the checks, how the judge did."""
    judge = verdict_word(case.judge_passed)
    return f"{case.name} · judge {judge} · checks {checks_count(case)} · judge was {case.judge_was}"


def total_seconds(cases: Sequence[SavedCase]) -> float:
    """How long the whole run took."""
    return sum(case.seconds for case in cases)


def total_tokens(cases: Sequence[SavedCase]) -> int:
    """Every token the run used."""
    return sum(case.tokens for case in cases)
