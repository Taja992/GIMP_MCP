"""What the Eval runs tab shows (gimp_viewer/runs.py), from saved results on disk."""

from pathlib import Path

from fake_results import a_case, write_saved_run

from gimp_viewer.runs import case_label, run_choices, summary_rows, total_seconds, total_tokens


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
        "Case": "circle",
        "Judge": "PASS",
        "Checks": "0/1",
        "Judge was": "too kind",
        "Rounds": 2,
        "Time (s)": 60,
        "Tokens": 12_600,
    }
    assert case_label(case) == "circle · judge PASS · checks 0/1 · judge was too kind"


def test_run_totals_add_up_every_case():
    cases = [a_case("circle"), a_case("smiley")]

    assert total_seconds(cases) == 120.0
    assert total_tokens(cases) == 25_200
