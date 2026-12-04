"""Shows saved evaluation results: the scoreboard in the terminal, and use_cases.md.

Reads only the saved format (eval_results.py), so the use-case file can be rebuilt
from a run folder at any time without running the models again:

    uv run --extra agent gimp-agent --report eval_results/2026-12-04_153012

use_cases.md is the hand-in "inputs and final outputs" file: a summary table, then
each case's request, input, every round (picture, tool calls, what the judge saw,
verdict), the deterministic checks and the final picture. The pictures sit next to
it in the same folder, so the folder can be copied anywhere (docs/evaluation/) whole.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from gimp_agent.eval_results import SavedCase, SavedResults, SavedRound, SavedRun, load_results
from gimp_agent.run_record import CallOutcome, Tokens

USE_CASES_FILE = "use_cases.md"

INTRO = (
    "Each case is scored twice: by the LLM judge's last verdict, and by deterministic "
    "checks that measure the final picture with code (Pillow, no model). "
    '"Judge was" compares the two: a right judge passes a case only when the request '
    "can be done and every check passed. The checks can't read text, so whether text "
    "says the right words is up to the judge alone."
)


def verdict_word(passed: bool) -> str:
    """PASS or FAIL."""
    return "PASS" if passed else "FAIL"


def checks_count(case: SavedCase) -> str:
    """Passed checks out of all, e.g. "3/4"."""
    return f"{sum(check.passed for check in case.checks)}/{len(case.checks)}"


@dataclass(frozen=True)
class Score:
    """A run's totals: how many cases passed their checks, and how the judge did."""

    cases: int
    checks_passed: int
    judge_right: int
    too_kind: int
    too_strict: int


def score(cases: Sequence[SavedCase]) -> Score:
    """Count the run's totals (the scoreboard, use_cases.md and the live page show them)."""
    words = [case.judge_was for case in cases]
    return Score(
        cases=len(cases),
        checks_passed=sum(case.checks_passed for case in cases),
        judge_right=words.count("right"),
        too_kind=words.count("too kind"),
        too_strict=words.count("too strict"),
    )


def totals(cases: Sequence[SavedCase]) -> list[str]:
    """The two summary lines: cases whose checks passed, and how often the judge was right."""
    total = score(cases)
    return [
        f"Checks passed: {total.checks_passed}/{total.cases} cases.",
        f"Judge right: {total.judge_right}/{total.cases} "
        f"(too kind {total.too_kind}, too strict {total.too_strict}).",
    ]


# ---------------------------------------------------------------- the terminal


def scoreboard(cases: Sequence[SavedCase]) -> str:
    """A plain-text table of every case (judge vs checks), then the totals."""
    lines = ["", f"{'case':<17}{'judge':<7}{'checks':<8}{'judge was':<11}{'time':<8}tokens"]
    for case in cases:
        lines.append(
            f"{case.name:<17}{verdict_word(case.judge_passed):<7}{checks_count(case):<8}"
            f"{case.judge_was:<11}{f'{case.seconds:.0f} s':<8}{case.tokens:,}"
        )
    return "\n".join([*lines, "", *totals(cases)])


# ---------------------------------------------------------------- use_cases.md


def cell(text: str) -> str:
    """Text made safe for one Markdown table cell or list line (no line breaks or pipes)."""
    return " ".join(text.split()).replace("|", "\\|")


def run_intro(run: SavedRun) -> list[str]:
    """The heading and how the run was set up."""
    return [
        "# gimp-agent evaluation",
        "",
        f"Run of {run.started}: drawer `{run.drawer}`, judge `{run.judge}`, up to "
        f"{run.max_rounds} rounds per case, thinking {'on' if run.thinking else 'off'}.",
        "",
        INTRO,
        "",
    ]


def summary_table(cases: Sequence[SavedCase]) -> list[str]:
    """One table row per case, each linking to its section, then the totals."""
    lines = [
        "| Case | Judge | Checks | Judge was | Rounds | Time | Tokens |",
        "|---|---|---|---|---|---|---|",
    ]
    lines += [
        f"| [{case.name}](#{case.name}) | {verdict_word(case.judge_passed)} | "
        f"{checks_count(case)} | {case.judge_was} | {len(case.rounds)} | "
        f"{case.seconds:.0f} s | {case.tokens:,} |"
        for case in cases
    ]
    return [*lines, "", *(f"- {line}" for line in totals(cases)), ""]  # a list: one per line


def tool_call_list(round_: SavedRound) -> str:
    """The drawer's calls in order, marking the ones that didn't work."""
    calls = [
        call.name if call.outcome is CallOutcome.OK else f"{call.name} ({call.outcome})"
        for call in round_.tool_calls
    ]
    return ", ".join(calls) or "none"


def token_text(tokens: Tokens | None) -> str:
    """e.g. "5,200 tokens", or "not counted"."""
    return f"{tokens.total:,} tokens" if tokens else "not counted"


def round_section(round_: SavedRound) -> list[str]:
    """One round: its picture, then what the drawer did and what the judge said."""
    lines = [f"### Round {round_.number}: {verdict_word(round_.passed)}", ""]
    if round_.picture:
        lines += [f"![round {round_.number} picture]({round_.picture})", ""]
    else:
        lines += ["_No picture this round._", ""]
    lines += [
        f"- **Drawer:** {cell(round_.note)}",
        f"- **Tool calls:** {tool_call_list(round_)}",
    ]
    if round_.description is not None:
        lines.append(f"- **Judge saw:** {cell(round_.description)}")
    if round_.differences:
        lines.append(f"- **Differences:** {cell('; '.join(round_.differences))}")
    for check, reason in round_.failed.items():
        lines.append(f"- **FAIL {check}:** {cell(reason)}")
    lines += [
        f"- **Time:** {round_.seconds:.0f} s; drawer {token_text(round_.draw_tokens)}, "
        f"judge {token_text(round_.judge_tokens)}",
        "",
    ]
    return lines


def checks_table(case: SavedCase) -> list[str]:
    """The deterministic checks: result, what was expected, what code measured."""
    lines = ["### Deterministic checks", "", "| Result | Check | Measured |", "|---|---|---|"]
    lines += [
        f"| {verdict_word(check.passed)} | {cell(check.name)} | {cell(check.reason)} |"
        for check in case.checks
    ]
    return [*lines, ""]


def case_section(case: SavedCase, run: SavedRun) -> list[str]:
    """Everything about one case, in the order it happened."""
    rounds = len(case.rounds)
    lines = [
        "---",
        "",
        f"## {case.name}",
        "",
        f"**Request:** {cell(case.request)}",
        "",
    ]
    if case.source_picture:
        lines += [f"**Input picture:** ![input picture]({case.source_picture})", ""]
    lines += [
        f"**Result:** judge {verdict_word(case.judge_passed)} after {rounds} of up to "
        f"{run.max_rounds} rounds; checks {checks_count(case)}; the judge was "
        f"{case.judge_was}; {case.seconds:.0f} s; {case.tokens:,} tokens.",
        "",
    ]
    if case.stopped:
        lines += [f"**Stopped early:** {cell(case.stopped)}", ""]
    for round_ in case.rounds:
        lines += round_section(round_)
    lines += checks_table(case)
    lines += ["### Final picture", ""]
    if case.final_picture:
        lines += [f"![final picture of {case.name}]({case.final_picture})", ""]
    else:
        lines += ["_This case made no image._", ""]
    return lines


def use_cases_markdown(results: SavedResults) -> str:
    """The whole use-case file."""
    lines = run_intro(results.run) + summary_table(results.cases)
    for case in results.cases:
        lines += case_section(case, results.run)
    return "\n".join(lines)


def write_use_cases(folder: Path) -> Path:
    """Read the run folder's saved results and write use_cases.md next to them.

    Raises:
        ResultsError: The folder isn't a readable run folder (from load_results).
    """
    path = folder / USE_CASES_FILE
    path.write_text(use_cases_markdown(load_results(folder)), encoding="utf-8")
    return path
