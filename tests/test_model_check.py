"""The model check against a fake Ollama: no Ollama needed to run these."""

import json

import httpx2
import pytest

from gimp_agent import cli
from gimp_agent.model_check import (
    DEFAULT_MODEL,
    DEFAULT_URL,
    MODEL_SETTING,
    THINKING_SETTING,
    URL_SETTING,
    ModelCheck,
    check_model,
    model_from_env,
    ollama_url_from_env,
    thinking_from_env,
)


def fake_ollama(models: dict[str, list[str]]) -> httpx2.MockTransport:
    """A fake Ollama that knows `models` (name -> capabilities) and answers /api/show."""

    def handle(request: httpx2.Request) -> httpx2.Response:
        assert request.url.path == "/api/show"
        name = json.loads(request.content)["model"]
        if name not in models:
            return httpx2.Response(404, json={"error": f"model '{name}' not found"})
        return httpx2.Response(200, json={"capabilities": models[name]})

    return httpx2.MockTransport(handle)


def test_model_with_vision_and_tools_is_ready():
    ollama = fake_ollama({"qwen3-vl:8b": ["completion", "vision", "tools", "thinking"]})
    result = check_model("qwen3-vl:8b", DEFAULT_URL, ollama)
    assert result.ok
    assert "qwen3-vl:8b is ready" in result.message


def test_missing_model_says_how_to_pull_it():
    result = check_model("qwen3-vl:8b", DEFAULT_URL, fake_ollama({}))
    assert not result.ok
    assert "ollama pull qwen3-vl:8b" in result.message


def test_text_only_model_is_refused():
    ollama = fake_ollama({"qwen2.5:7b-instruct": ["completion", "tools"]})
    result = check_model("qwen2.5:7b-instruct", DEFAULT_URL, ollama)
    assert not result.ok
    assert "can't see the GIMP preview pictures" in result.message
    assert "call the GIMP tools" not in result.message  # it can do that part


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
