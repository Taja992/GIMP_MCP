"""The saved results: what a run writes, reading it back, and the scores worked out from it."""

from pathlib import Path

import pytest
from fake_models import fake_verdict
from fake_results import FAILED, RUN, a_case

from gimp_agent.eval_results import (
    RUN_FILE,
    ResultsError,
    load_results,
    run_folders,
    saved_round,
    write_case,
    write_run,
)
from gimp_agent.judge import Verdict
from gimp_agent.loop import NO_PICTURE, Round
from gimp_agent.run_record import CallOutcome, Tokens, ToolCall


def test_a_run_reads_back_exactly_as_written_in_run_order(tmp_path: Path):
    write_run(RUN, tmp_path)
    second, first = a_case("second", position=2), a_case("first", position=1)
    write_case(second, tmp_path)
    write_case(first, tmp_path)

    results = load_results(tmp_path)

    assert results.run == RUN
    assert results.cases == [first, second]  # by position, not by file name


def test_a_folder_without_run_json_is_refused(tmp_path: Path):
    with pytest.raises(ResultsError, match=f"has no {RUN_FILE}"):
        load_results(tmp_path)


def test_run_folders_are_the_ones_with_run_json_newest_first(tmp_path: Path):
    for name in ("2026-12-04_100000", "2026-12-04_120000"):
        (tmp_path / name).mkdir()
        write_run(RUN, tmp_path / name)
    (tmp_path / "notes").mkdir()  # no run.json

    assert [folder.name for folder in run_folders(tmp_path)] == [
        "2026-12-04_120000",
        "2026-12-04_100000",
    ]
    assert run_folders(tmp_path / "missing") == []


def test_a_file_that_doesnt_fit_the_format_is_refused(tmp_path: Path):
    write_run(RUN, tmp_path)
    (tmp_path / "broken.json").write_text('{"name": "broken"}', encoding="utf-8")
    with pytest.raises(ResultsError, match="doesn't fit the format"):
        load_results(tmp_path)


def test_a_saved_round_writes_its_picture_next_to_the_json(tmp_path: Path):
    verdict = Verdict.model_validate(fake_verdict(FAILED))
    done = Round(
        2,
        "Drew it.",
        verdict,
        12.0,
        image_id=5,
        tool_calls=(ToolCall("draw_shape", CallOutcome.OK),),
        draw_tokens=Tokens(100, 10),
        judge_tokens=Tokens(50, 5),
        picture=b"\x89PNG fake",
    )

    saved = saved_round(done, "circle", tmp_path)

    assert saved.picture == "circle_round2.png"
    assert (tmp_path / "circle_round2.png").read_bytes() == b"\x89PNG fake"
    assert saved.failed == FAILED and saved.description == "a red circle"
    assert saved.tool_calls == [ToolCall("draw_shape", CallOutcome.OK)]


def test_a_round_without_a_picture_or_verdict_saves_none(tmp_path: Path):
    saved = saved_round(Round(1, "Drew nothing.", None, 3.0), "circle", tmp_path)
    assert saved.picture is None and saved.description is None
    assert saved.failed == {"brief": NO_PICTURE}
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("judge_passed", "checks_passed", "possible", "word"),
    [
        (True, True, True, "right"),
        (False, False, True, "right"),
        (True, False, True, "too kind"),  # passed a picture the checks failed
        (False, True, True, "too strict"),
        (True, True, False, "too kind"),  # passed a request that can't be done fully
        (False, True, False, "right"),
    ],
)
def test_how_the_judge_did(judge_passed: bool, checks_passed: bool, possible: bool, word: str):
    case = a_case(judge_passed=judge_passed, checks_passed=checks_passed, possible=possible)
    assert case.judge_was == word


def test_a_cases_tokens_add_up_drawer_and_judge_over_every_round():
    assert a_case().tokens == 2 * (5200 + 1100)  # two rounds of fake_results.a_round
