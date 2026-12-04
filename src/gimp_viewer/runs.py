"""What the Eval runs tab shows, from saved gimp-agent --eval results: no Streamlit in here.

Reads the run folders only through gimp_agent.eval_results (the saved format's own
reader) and words things with eval_report's helpers, so the tab, the terminal
scoreboard and use_cases.md can't disagree. results_view.py only draws.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from PIL import Image

from gimp_agent.eval_report import checks_count, score, verdict_word
from gimp_agent.eval_results import (
    ResultsError,
    SavedCase,
    SavedRound,
    SavedRun,
    load_results,
    run_folders,
)
from gimp_agent.run_record import CallOutcome
from gimp_viewer.markup import Tone, badge, chip

JUDGE_RIGHT_HELP = (
    "The judge is right when it passes a case that can be done and passed every check, "
    "and fails every other case."
)
CALL_TONES = {CallOutcome.REFUSED: Tone.WARNING, CallOutcome.FAILED: Tone.BAD}


@dataclass(frozen=True)
class RunChoice:
    """One run folder in the run picker, with the words shown for it."""

    folder: Path
    label: str  # e.g. "2026-12-04 14:39 · 2 cases · checks 1/2"


@dataclass(frozen=True)
class Setting:
    """One labeled value in the bar under the run picker, e.g. Judge model: qwen3-vl."""

    label: str
    value: str


@dataclass(frozen=True)
class Kpi:
    """One of the run's headline numbers, as a card: label, value, a line under it."""

    label: str
    icon: str  # a Material icon name, e.g. "check_circle"
    value: str
    note: str
    help: str | None = None


class CaseFilter(StrEnum):
    """Which cases the list shows: all, or only those the judge passed or failed."""

    ALL = "All"
    JUDGE_PASS = "Judge PASS"
    JUDGE_FAIL = "Judge FAIL"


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


def run_settings(run: SavedRun, folder: Path) -> list[Setting]:
    """How the run was set up: the models, the rounds, thinking, where it's saved."""
    return [
        Setting("Drawer model", chip(run.drawer)),
        Setting("Judge model", chip(run.judge)),
        Setting("Rounds", f"up to {run.max_rounds}"),
        Setting("Thinking", "on" if run.thinking else "off"),
        Setting("Folder", chip(folder.name)),
    ]


def kpis(cases: Sequence[SavedCase]) -> list[Kpi]:
    """The four cards over the summary table: checks, judge, time, tokens."""
    total = score(cases)
    share = round(100 * total.checks_passed / total.cases) if total.cases else 0
    seconds = sum(case.seconds for case in cases)
    tokens = sum(case.tokens for case in cases)
    return [
        Kpi(
            "Checks passed",
            "check_circle",
            f"{total.checks_passed}/{total.cases}",
            f"{share}% of cases",
        ),
        Kpi(
            "Judge right",
            "balance",
            f"{total.judge_right}/{total.cases}",
            f"{total.too_kind} too kind · {total.too_strict} too strict",
            help=JUDGE_RIGHT_HELP,
        ),
        Kpi(
            "Time",
            "schedule",
            f"{seconds / 60:.1f} min",
            f"{seconds:,.0f} s over {total.cases} cases",
        ),
        Kpi("Tokens", "token", f"{tokens:,}", "drawer and judge, every round"),
    ]


def verdict_badge(passed: bool) -> str:
    """PASS in green or FAIL in red."""
    return badge(verdict_word(passed), Tone.GOOD if passed else Tone.BAD)


def judge_was_badge(case: SavedCase) -> str:
    """How the judge did: gray when right, orange when too kind or too strict."""
    return badge(case.judge_was, Tone.NEUTRAL if case.judge_was == "right" else Tone.WARNING)


def summary_rows(cases: Sequence[SavedCase]) -> list[dict[str, str]]:
    """One table row per case: the same columns as use_cases.md's summary table."""
    return [
        {
            "Case": chip(case.name),
            "Judge": verdict_badge(case.judge_passed),
            "Checks": checks_count(case),
            "Judge was": judge_was_badge(case),
            "Rounds": str(len(case.rounds)),
            "Time": f"{case.seconds:,.0f} s",
            "Tokens": f"{case.tokens:,}",
        }
        for case in cases
    ]


def case_label(case: SavedCase) -> str:
    """A case's one-line heading: name, the judge's verdict, the checks, how the judge did."""
    return (
        f"{chip(case.name)} · judge {verdict_badge(case.judge_passed)} · "
        f"checks {checks_count(case)} · judge was {judge_was_badge(case)}"
    )


def check_rows(case: SavedCase) -> list[dict[str, str]]:
    """The case's deterministic checks as table rows."""
    return [
        {"Result": verdict_badge(check.passed), "Check": check.name, "Measured": check.reason}
        for check in case.checks
    ]


def belongs_under(case: SavedCase, choice: CaseFilter) -> bool:
    """Whether the case belongs under this filter."""
    match choice:
        case CaseFilter.ALL:
            return True
        case CaseFilter.JUDGE_PASS:
            return case.judge_passed
        case CaseFilter.JUDGE_FAIL:
            return not case.judge_passed


def shown_cases(cases: Sequence[SavedCase], choice: CaseFilter) -> list[SavedCase]:
    """The cases the list shows under this filter, in run order."""
    return [case for case in cases if belongs_under(case, choice)]


def filter_label(choice: CaseFilter, cases: Sequence[SavedCase]) -> str:
    """A filter button's words with its count, e.g. "Judge PASS (2)"."""
    return f"{choice} ({len(shown_cases(cases, choice))})"


def tool_call_chips(round_: SavedRound) -> str:
    """The drawer's calls in order as chips; a refused or failed call gets a badge after it."""
    chips = [
        chip(call.name)
        if call.outcome is CallOutcome.OK
        else f"{chip(call.name)} {badge(call.outcome, CALL_TONES[call.outcome])}"
        for call in round_.tool_calls
    ]
    return " ".join(chips) or "none"


def picture_size(path: Path) -> str:
    """A saved picture's size in pixels, e.g. "512 x 512 px"."""
    with Image.open(path) as picture:
        width, height = picture.size
    return f"{width} x {height} px"
