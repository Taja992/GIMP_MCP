"""The gimp-agent command (cli.main), with the model check and setup faked out."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from dotenv import dotenv_values
from fake_results import RUN, a_case

from gimp_agent import cli, settings
from gimp_agent.eval_report import USE_CASES_FILE
from gimp_agent.eval_results import write_case, write_run
from gimp_agent.model_check import JUDGE_NEEDS, NEEDED_CAPABILITIES, ModelCheck
from gimp_agent.settings import JUDGE_MODEL_SETTING, MODEL_SETTING, THINKING_SETTING


def protect_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Set every setting through monkeypatch, so values cli.main loads are undone after the test."""
    for name, value in dotenv_values(settings.EXAMPLE_FILE).items():
        monkeypatch.setenv(name, value or "")


@pytest.fixture
def env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A temporary .env with the defaults, which cli.main reads instead of the real one."""
    path = tmp_path / ".env"
    shutil.copyfile(settings.EXAMPLE_FILE, path)
    monkeypatch.setattr(settings, "ENV_FILE", path)
    protect_settings(monkeypatch)
    return path


def test_cli_without_extras_says_how_to_run_it(monkeypatch, capsys):
    monkeypatch.setattr(cli, "extras_installed", lambda: False)
    assert cli.main(["--check"]) == 1
    assert "uv run --extra agent gimp-agent" in capsys.readouterr().out


@pytest.mark.parametrize(
    "argv",
    [
        ["a red circle", "--check"],
        ["--setup", "--check"],
        ["a red circle", "--setup"],
        ["a red circle", "--eval"],
    ],
)
def test_cli_takes_one_mode_at_a_time(capsys, argv):
    with pytest.raises(SystemExit) as stopped:  # argparse exits on bad arguments
        cli.main(argv)
    assert stopped.value.code == 2  # argparse's "wrong usage" exit code
    assert "not allowed with" in capsys.readouterr().err


def test_case_only_works_with_eval(capsys):
    with pytest.raises(SystemExit) as stopped:
        cli.main(["--case", "circle"])
    assert stopped.value.code == 2
    assert "--case only works with --eval" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("argv", "names"),
    [(["--eval"], None), (["--eval", "--case", "circle, crop"], ["circle", "crop"])],
)
@pytest.mark.usefixtures("env_file")
def test_eval_runs_the_chosen_cases(monkeypatch, argv, names):
    monkeypatch.setattr(cli, "extras_installed", lambda: True)
    picked = []

    def fake_run_eval(case_names):
        picked.append(case_names)
        return 0

    monkeypatch.setattr(cli, "run_eval", fake_run_eval)
    assert cli.main(argv) == 0
    assert picked == [names]


def test_report_rebuilds_the_use_case_file_without_settings(monkeypatch, capsys, tmp_path):
    # No .env and no models: --report only reads saved files.
    monkeypatch.setattr(cli, "extras_installed", lambda: True)
    monkeypatch.setattr(settings, "ENV_FILE", tmp_path / "missing.env")
    write_run(RUN, tmp_path)
    write_case(a_case("circle"), tmp_path)

    assert cli.main(["--report", str(tmp_path)]) == 0
    assert (tmp_path / USE_CASES_FILE).exists()
    assert capsys.readouterr().out.startswith("Wrote ")


def test_report_on_a_folder_that_isnt_a_run_says_so(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(cli, "extras_installed", lambda: True)
    assert cli.main(["--report", str(tmp_path)]) == 1
    assert capsys.readouterr().out.startswith("Problem: ")


@pytest.mark.parametrize(("ok", "exit_code"), [(True, 0), (False, 1)])
@pytest.mark.usefixtures("env_file")
def test_cli_check_prints_result_and_exit_code(monkeypatch, capsys, ok, exit_code):
    monkeypatch.setattr(cli, "extras_installed", lambda: True)
    monkeypatch.setattr(
        cli, "check_model", lambda model, *, ollama_url, needs: ModelCheck(ok, "message")
    )
    assert cli.main(["--check"]) == exit_code
    assert capsys.readouterr().out.startswith("OK: " if ok else "Problem: ")


@pytest.mark.usefixtures("env_file")
def test_cli_setup_runs_setup(monkeypatch, capsys):
    monkeypatch.setattr(cli, "extras_installed", lambda: True)

    def fake_setup(model, *, ollama_url, report, needs):
        report("Downloading...")  # progress lines go straight to the screen
        return ModelCheck(True, "set up")

    monkeypatch.setattr(cli, "setup_model", fake_setup)
    assert cli.main(["--setup"]) == 0
    assert capsys.readouterr().out.splitlines() == ["Downloading...", "OK: set up"]


@pytest.mark.usefixtures("env_file")
def test_cli_check_checks_both_models(monkeypatch, capsys):
    monkeypatch.setattr(cli, "extras_installed", lambda: True)
    monkeypatch.setenv(MODEL_SETTING, "qwen3-vl:8b-instruct")
    monkeypatch.setenv(JUDGE_MODEL_SETTING, "gemma3:12b")
    checked = []

    def fake_check(model, *, ollama_url, needs):
        checked.append((model, needs))
        return ModelCheck(model == "qwen3-vl:8b-instruct", f"{model} message")

    monkeypatch.setattr(cli, "check_model", fake_check)
    assert cli.main(["--check"]) == 1  # one of the two isn't ready
    assert checked == [("qwen3-vl:8b-instruct", NEEDED_CAPABILITIES), ("gemma3:12b", JUDGE_NEEDS)]
    assert capsys.readouterr().out.splitlines() == [
        "OK: qwen3-vl:8b-instruct message",
        "Problem: gemma3:12b message",
    ]


@pytest.mark.usefixtures("env_file")
def test_cli_refuses_a_bad_setting_before_starting(monkeypatch, capsys):
    # A typo in .env must be one clear line, not a crash halfway through a run.
    monkeypatch.setattr(cli, "extras_installed", lambda: True)
    monkeypatch.setenv(THINKING_SETTING, "flase")
    assert cli.main(["--check"]) == 1
    out = capsys.readouterr().out
    assert out.startswith(f"Problem: {THINKING_SETTING}='flase' is not on or off")


def test_cli_without_env_file_says_to_run_setup(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(cli, "extras_installed", lambda: True)
    monkeypatch.setattr(settings, "ENV_FILE", tmp_path / ".env")  # not there
    assert cli.main(["--check"]) == 1
    assert capsys.readouterr().out.startswith("Problem: No .env")


def test_cli_setup_makes_the_env_file_first(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(cli, "extras_installed", lambda: True)
    monkeypatch.setattr(settings, "ENV_FILE", tmp_path / ".env")
    protect_settings(monkeypatch)
    monkeypatch.setattr(
        cli, "setup_model", lambda model, *, ollama_url, report, needs: ModelCheck(True, "ok")
    )

    assert cli.main(["--setup"]) == 0
    assert (tmp_path / ".env").exists()
    assert capsys.readouterr().out.splitlines()[0].startswith("Made .env from .env.example")


def test_command_does_not_import_the_extra_packages():
    # cli.py must start without the `agent` extra (PydanticAI, python-dotenv), so it can
    # tell users to add --extra agent. It imports settings.py, so that must not import
    # dotenv at the top either. A fresh Python process: this one has imported both.
    code = "import sys, gimp_agent.cli; print(sorted({'pydantic_ai', 'dotenv'} & set(sys.modules)))"
    output = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout
    assert output.strip() == "[]"
