"""The model check and the command, against a fake Ollama: no Ollama needed."""

import shutil
from pathlib import Path

import httpx2
import pytest
from dotenv import dotenv_values
from fake_ollama import VISION_MODEL, FakeOllama

from gimp_agent import cli, settings
from gimp_agent.model_check import (
    JUDGE_NEEDS,
    NEEDED_CAPABILITIES,
    ModelCheck,
    check_model,
    context_copy_name,
    models_from_env,
)
from gimp_agent.settings import (
    DEFAULT_MODEL,
    DEFAULT_URL,
    JUDGE_MODEL_SETTING,
    MODEL_SETTING,
    THINKING_SETTING,
)


def test_set_up_model_with_vision_and_tools_is_ready():
    ollama = FakeOllama({"qwen3-vl:8b-instruct-16k": VISION_MODEL})
    result = check_model("qwen3-vl:8b-instruct", DEFAULT_URL, ollama.transport)
    assert result.ok
    assert "qwen3-vl:8b-instruct-16k is ready" in result.message
    assert ollama.requests == [("/api/show", {"model": "qwen3-vl:8b-instruct-16k"})]


def test_model_without_its_copy_says_to_run_setup():
    ollama = FakeOllama({"qwen3-vl:8b-instruct": VISION_MODEL})  # base only, no -16k copy
    result = check_model("qwen3-vl:8b-instruct", DEFAULT_URL, ollama.transport)
    assert not result.ok
    assert "isn't set up yet" in result.message
    assert "gimp-agent --setup" in result.message


def test_text_only_model_is_refused():
    ollama = FakeOllama({"qwen2.5:7b-instruct-16k": ["completion", "tools"]})
    result = check_model("qwen2.5:7b-instruct", DEFAULT_URL, ollama.transport)
    assert not result.ok
    assert "can't see the GIMP preview pictures" in result.message
    assert "call the GIMP tools" not in result.message  # it can do that part


@pytest.mark.parametrize(
    ("model", "copy"),
    [
        ("qwen3-vl:8b-instruct", "qwen3-vl:8b-instruct-16k"),
        ("llava", "llava:latest-16k"),  # no tag means :latest in Ollama
        ("hf.co/user/model-GGUF:Q5_K_M", "hf.co/user/model-GGUF:Q5_K_M-16k"),
        ("localhost:5000/llava", "localhost:5000/llava:latest-16k"),  # a port, not a tag
    ],
)
def test_context_copy_name(model, copy):
    assert context_copy_name(model) == copy


def test_ollama_not_running():
    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("connection refused", request=request)

    result = check_model(DEFAULT_MODEL, DEFAULT_URL, httpx2.MockTransport(refuse))
    assert not result.ok
    assert "Can't reach Ollama" in result.message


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
    "argv", [["a red circle", "--check"], ["--setup", "--check"], ["a red circle", "--setup"]]
)
def test_cli_takes_one_mode_at_a_time(capsys, argv):
    with pytest.raises(SystemExit) as stopped:  # argparse exits on bad arguments
        cli.main(argv)
    assert stopped.value.code == 2  # argparse's "wrong usage" exit code
    assert "not allowed with" in capsys.readouterr().err


@pytest.mark.parametrize(("ok", "exit_code"), [(True, 0), (False, 1)])
@pytest.mark.usefixtures("env_file")
def test_cli_check_prints_result_and_exit_code(monkeypatch, capsys, ok, exit_code):
    monkeypatch.setattr(cli, "extras_installed", lambda: True)
    monkeypatch.setattr(cli, "check_model", lambda model, url, needs: ModelCheck(ok, "message"))
    assert cli.main(["--check"]) == exit_code
    assert capsys.readouterr().out.startswith("OK: " if ok else "Problem: ")


@pytest.mark.usefixtures("env_file")
def test_cli_setup_runs_setup(monkeypatch, capsys):
    monkeypatch.setattr(cli, "extras_installed", lambda: True)

    def fake_setup(model, url, report, needs):
        report("Downloading...")  # progress lines go straight to the screen
        return ModelCheck(True, "set up")

    monkeypatch.setattr(cli, "setup_model", fake_setup)
    assert cli.main(["--setup"]) == 0
    assert capsys.readouterr().out.splitlines() == ["Downloading...", "OK: set up"]


def test_same_judge_model_is_set_up_once(monkeypatch):
    monkeypatch.setenv(MODEL_SETTING, "llava:13b")
    monkeypatch.delenv(JUDGE_MODEL_SETTING, raising=False)
    assert models_from_env() == [("llava:13b", NEEDED_CAPABILITIES)]  # set up once, not twice


def test_separate_judge_model_only_needs_vision(monkeypatch):
    monkeypatch.setenv(MODEL_SETTING, "qwen3-vl:8b-instruct")
    monkeypatch.setenv(JUDGE_MODEL_SETTING, " gemma3:12b ")
    assert models_from_env() == [
        ("qwen3-vl:8b-instruct", NEEDED_CAPABILITIES),
        ("gemma3:12b", JUDGE_NEEDS),
    ]
    assert JUDGE_NEEDS.keys() == {"vision"}  # the judge never calls tools


def test_judge_model_without_tools_is_ready():
    ollama = FakeOllama({"gemma3:12b-16k": ["completion", "vision"]})
    result = check_model("gemma3:12b", DEFAULT_URL, ollama.transport, JUDGE_NEEDS)
    assert result.ok
    assert "call the GIMP tools" not in result.message


@pytest.mark.usefixtures("env_file")
def test_cli_check_checks_both_models(monkeypatch, capsys):
    monkeypatch.setattr(cli, "extras_installed", lambda: True)
    monkeypatch.setenv(MODEL_SETTING, "qwen3-vl:8b-instruct")
    monkeypatch.setenv(JUDGE_MODEL_SETTING, "gemma3:12b")
    checked = []

    def fake_check(model, url, needs):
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
        cli, "setup_model", lambda model, url, report, needs: ModelCheck(True, "ok")
    )

    assert cli.main(["--setup"]) == 0
    assert (tmp_path / ".env").exists()
    assert capsys.readouterr().out.splitlines()[0].startswith("Made .env from .env.example")
