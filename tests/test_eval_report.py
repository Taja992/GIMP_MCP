"""Showing saved results: the terminal scoreboard and use_cases.md."""

from pathlib import Path

import pytest
from fake_results import RUN, a_case

from gimp_agent.eval_report import (
    USE_CASES_FILE,
    Score,
    cell,
    score,
    scoreboard,
    use_cases_markdown,
    write_use_cases,
)
from gimp_agent.eval_results import ResultsError, SavedCase, SavedResults, write_case, write_run


def test_scoreboard_lists_every_case_and_the_totals():
    board = scoreboard(
        [a_case("circle"), a_case("smiley", judge_passed=True, checks_passed=False)]
    ).splitlines()

    assert board[2].split() == ["circle", "PASS", "1/1", "right", "60", "s", "12,600"]
    assert board[3].split() == ["smiley", "PASS", "0/1", "too", "kind", "60", "s", "12,600"]
    assert board[-2] == "Checks passed: 1/2 cases."
    assert board[-1] == "Judge right: 1/2 (too kind 1, too strict 0)."


def test_the_score_counts_checks_and_how_the_judge_did():
    cases = [
        a_case("circle"),
        a_case("smiley", judge_passed=True, checks_passed=False),  # too kind
        a_case("house", judge_passed=False),  # too strict
    ]

    assert score(cases) == Score(cases=3, checks_passed=2, judge_right=1, too_kind=1, too_strict=1)


def markdown(*cases: SavedCase) -> str:
    """use_cases.md for these cases, from the shared fake run."""
    return use_cases_markdown(SavedResults(RUN, list(cases)))


def test_use_cases_start_with_the_run_and_a_linked_summary_table():
    text = markdown(a_case("circle"))
    assert text.startswith("# gimp-agent evaluation")
    assert "drawer `drawer-16k`, judge `judge-16k`, up to 3 rounds" in text
    assert "| [circle](#circle) | PASS | 1/1 | right | 2 | 60 s | 12,600 |" in text
    assert "\n- Checks passed: 1/1 cases.\n- Judge right: 1/1" in text  # a list, not one paragraph


def test_each_case_shows_its_rounds_checks_and_final_picture():
    text = markdown(a_case("circle"))
    assert "## circle" in text
    assert "**Request:** a red circle in the middle" in text
    assert "### Round 1: FAIL" in text and "### Round 2: PASS" in text
    assert "![round 1 picture](demo_round1.png)" in text
    assert "- **Tool calls:** create_canvas, draw_shape (refused)" in text
    assert "- **Judge saw:** a red circle" in text
    assert "- **FAIL layout:** the circle is in the corner" in text
    assert "drawer 5,200 tokens, judge 1,100 tokens" in text
    assert "| PASS | the canvas is 512 x 512 | the canvas is 512 x 512 |" in text
    assert "![final picture of circle](circle.png)" in text


def test_a_case_without_a_final_image_says_so():
    case = a_case("missing_file").model_copy(update={"final_picture": None, "stopped": "no file"})
    text = markdown(case)
    assert "_This case made no image._" in text
    assert "**Stopped early:** no file" in text


def test_cell_keeps_a_table_row_on_one_line():
    assert cell("a | b\nc") == "a \\| b c"


def test_write_use_cases_rebuilds_the_file_from_the_saved_results(tmp_path: Path):
    write_run(RUN, tmp_path)
    write_case(a_case("circle"), tmp_path)

    path = write_use_cases(tmp_path)

    assert path == tmp_path / USE_CASES_FILE
    assert "## circle" in path.read_text(encoding="utf-8")


def test_write_use_cases_refuses_a_folder_that_isnt_a_run(tmp_path: Path):
    with pytest.raises(ResultsError):
        write_use_cases(tmp_path)
