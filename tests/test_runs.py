"""What the Eval runs tab shows (gimp_viewer/runs.py), from saved results on disk."""

from pathlib import Path

from fake_results import RUN, a_case, a_round, write_saved_run
from helpers import red_circle

from gimp_viewer.runs import (
    CaseFilter,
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
)


def test_runs_are_offered_newest_first_and_a_broken_one_still_shows(tmp_path: Path):
    write_saved_run(tmp_path / "2026-12-04_100000", a_case("circle"))
    write_saved_run(tmp_path / "2026-12-04_120000", a_case("circle"), a_case("smiley"))
    broken = tmp_path / "2026-12-04_130000"
    broken.mkdir()
    (broken / "run.json").write_text("{}", encoding="utf-8")  # doesn't fit the format
    (tmp_path / "not_a_run").mkdir()  # no run.json: not offered

    choices = run_choices(tmp_path)

    assert [choice.folder.name for choice in choices] == [
        "2026-12-04_130000",
        "2026-12-04_120000",
        "2026-12-04_100000",
    ]
    assert choices[0].label == "2026-12-04_130000 (can't be read)"
    assert choices[1].label == "2026-12-04 15:30 · 2 cases · checks 2/2"


def test_no_results_folder_means_no_runs(tmp_path: Path):
    assert run_choices(tmp_path / "missing") == []


def test_summary_rows_and_labels_use_the_reports_words():
    case = a_case("circle", judge_passed=True, checks_passed=False)

    [row] = summary_rows([case])

    assert row == {
        "Case": "`circle`",
        "Judge": ":green-badge[PASS]",
        "Checks": "0/1",
        "Judge was": ":orange-badge[too kind]",
        "Rounds": "2",
        "Time": "60 s",
        "Tokens": "12,600",
    }
    assert case_label(case) == (
        "`circle` · judge :green-badge[PASS] · checks 0/1 · judge was :orange-badge[too kind]"
    )


def test_a_right_judge_gets_a_quiet_badge_and_checks_get_verdicts():
    case = a_case("circle", judge_passed=False, checks_passed=False)

    assert summary_rows([case])[0]["Judge was"] == ":gray-badge[right]"
    assert check_rows(case) == [
        {
            "Result": ":red-badge[FAIL]",
            "Check": "the canvas is 512 x 512",
            "Measured": "the canvas is 512 x 512",
        }
    ]


def test_run_totals_add_up_every_case():
    cases = [a_case("circle"), a_case("smiley", judge_passed=False, checks_passed=False)]

    cards = {card.label: card for card in kpis(cases)}

    assert (cards["Checks passed"].value, cards["Checks passed"].note) == ("1/2", "50% of cases")
    assert cards["Judge right"].value == "2/2"
    assert cards["Judge right"].note == "0 too kind · 0 too strict"
    assert (cards["Time"].value, cards["Time"].note) == ("2.0 min", "120 s over 2 cases")
    assert cards["Tokens"].value == "25,200"


def test_an_empty_run_has_no_share_to_divide():
    assert kpis([])[0].note == "0% of cases"


def test_the_settings_bar_names_the_models_and_the_folder(tmp_path: Path):
    settings = {setting.label: setting.value for setting in run_settings(RUN, tmp_path / "run")}

    assert settings == {
        "Drawer model": "`drawer-16k`",
        "Judge model": "`judge-16k`",
        "Rounds": "up to 3",
        "Thinking": "off",
        "Folder": "`run`",
    }


def test_the_filter_shows_the_cases_the_judge_passed_or_failed():
    passed, failed = a_case("circle"), a_case("smiley", judge_passed=False)
    cases = [passed, failed]

    assert shown_cases(cases, CaseFilter.ALL) == cases
    assert shown_cases(cases, CaseFilter.JUDGE_PASS) == [passed]
    assert shown_cases(cases, CaseFilter.JUDGE_FAIL) == [failed]
    assert filter_label(CaseFilter.JUDGE_PASS, cases) == "Judge PASS (1)"


def test_tool_calls_become_chips_with_a_badge_when_they_did_not_work():
    assert tool_call_chips(a_round()) == "`create_canvas` `draw_shape` :orange-badge[refused]"


def test_a_picture_reports_its_size(tmp_path: Path):
    path = tmp_path / "picture.png"
    red_circle().save(path)

    assert picture_size(path) == "512 x 512 px"
