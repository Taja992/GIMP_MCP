"""The model check and the command, against a fake Ollama: no Ollama needed."""

import httpx2
import pytest
from fake_ollama import VISION_MODEL, FakeOllama

from gimp_agent import cli
from gimp_agent.model_check import (
    DEFAULT_MODEL,
    DEFAULT_URL,
    MODEL_SETTING,
    THINKING_SETTING,
    URL_SETTING,
    ModelCheck,
    check_model,
    context_copy_name,
    model_from_env,
    ollama_url_from_env,
    thinking_from_env,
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


def test_settings_have_defaults(monkeypatch):
    monkeypatch.delenv(MODEL_SETTING, raising=False)
    monkeypatch.delenv(URL_SETTING, raising=False)
    assert model_from_env() == DEFAULT_MODEL
    assert ollama_url_from_env() == DEFAULT_URL


def test_settings_are_read(monkeypatch):
    monkeypatch.setenv(MODEL_SETTING, " llava:13b ")
    monkeypatch.setenv(URL_SETTING, "http://192.168.1.5:11434/")
    assert model_from_env() == "llava:13b"
    assert ollama_url_from_env() == "http://192.168.1.5:11434"  # trailing / removed


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, False), ("", False), ("0", False), ("off", False), ("1", True), (" Yes ", True)],
)
def test_thinking_setting(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv(THINKING_SETTING, raising=False)
    else:
        monkeypatch.setenv(THINKING_SETTING, value)
    assert thinking_from_env() is expected


def test_cli_without_extras_says_how_to_run_it(monkeypatch, capsys):
    monkeypatch.setattr(cli, "extras_installed", lambda: False)
    assert cli.main(["--check"]) == 1
    assert "uv run --extra agent gimp-agent" in capsys.readouterr().out


@pytest.mark.parametrize(("ok", "exit_code"), [(True, 0), (False, 1)])
def test_cli_check_prints_result_and_exit_code(monkeypatch, capsys, ok, exit_code):
    monkeypatch.setattr(cli, "extras_installed", lambda: True)
    monkeypatch.setattr(cli, "check_model", lambda model, url: ModelCheck(ok, "message"))
    assert cli.main(["--check"]) == exit_code
    assert capsys.readouterr().out.startswith("OK: " if ok else "Problem: ")


def test_cli_setup_runs_setup(monkeypatch, capsys):
    monkeypatch.setattr(cli, "extras_installed", lambda: True)

    def fake_setup(model, url, report):
        report("Downloading...")  # progress lines go straight to the screen
        return ModelCheck(True, "set up")

    monkeypatch.setattr(cli, "setup_model", fake_setup)
    assert cli.main(["--setup"]) == 0
    assert capsys.readouterr().out.splitlines() == ["Downloading...", "OK: set up"]
