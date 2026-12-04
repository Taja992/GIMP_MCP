"""gimp-agent's settings: the readers and the .env file. The real .env is never touched."""

import os
import re
from pathlib import Path

import pytest
from dotenv import dotenv_values

from gimp_agent import settings
from gimp_agent.settings import (
    DEFAULT_MODEL,
    DEFAULT_URL,
    EXAMPLE_FILE,
    JUDGE_MODEL_SETTING,
    MODEL_SETTING,
    SETTINGS,
    THINKING_SETTING,
    URL_SETTING,
    SettingsError,
    fresh_settings,
    judge_model_from_env,
    load_settings,
    make_env_file,
    model_from_env,
    ollama_url_from_env,
    server_environment,
    settings_problem,
    thinking_from_env,
)
from gimp_mcp.config import (
    ALLOW_PYTHON_SETTING,
    FULL,
    LITE,
    PORT_SETTING,
    PROFILE_SETTING,
    log_path_from_env,
    max_rounds_from_env,
    port_from_env,
    preview_size_from_env,
    timeout_from_env,
)

ROOT = Path(__file__).parent.parent
SETTING_NAME = re.compile(r"GIMP_(?:AGENT|MCP)_[A-Z_]+")
# The agent sets these itself: it always draws with execute_python, on the full profile.
NOT_IN_ENV_FILE = {ALLOW_PYTHON_SETTING, PROFILE_SETTING}


def example_values() -> dict[str, str | None]:
    return dotenv_values(EXAMPLE_FILE)


def write_env(tmp_path: Path, text: str) -> Path:
    path = tmp_path / ".env"
    path.write_text(text, encoding="utf-8")
    return path


# --- Guards: .env.example can't drift from the code ---


def test_example_lists_exactly_the_settings_in_order():
    assert list(example_values()) == list(SETTINGS)


def test_example_values_are_the_code_defaults(monkeypatch: pytest.MonkeyPatch):
    def read_all():
        return (
            model_from_env(),
            judge_model_from_env(),
            ollama_url_from_env(),
            thinking_from_env(),
            max_rounds_from_env(),
            port_from_env(),
            timeout_from_env(),
            preview_size_from_env(FULL),  # the agent's server is always full
            log_path_from_env(),
        )

    for name in SETTINGS:
        monkeypatch.delenv(name, raising=False)
    defaults = read_all()
    for name, value in example_values().items():
        monkeypatch.setenv(name, value or "")
    assert read_all() == defaults


def test_every_setting_the_code_reads_is_in_the_env_file():
    in_code = {
        name
        for path in (ROOT / "src").rglob("*.py")
        for name in SETTING_NAME.findall(path.read_text(encoding="utf-8"))
    }
    assert in_code - NOT_IN_ENV_FILE == set(SETTINGS)


# --- Readers ---


def test_readers_have_defaults(monkeypatch: pytest.MonkeyPatch):
    for name in (MODEL_SETTING, JUDGE_MODEL_SETTING, URL_SETTING, THINKING_SETTING):
        monkeypatch.delenv(name, raising=False)
    assert model_from_env() == DEFAULT_MODEL
    assert judge_model_from_env() == DEFAULT_MODEL  # the drawing model judges too
    assert ollama_url_from_env() == DEFAULT_URL
    assert thinking_from_env() is False


def test_readers_trim_what_they_read(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(MODEL_SETTING, " llava:13b ")
    monkeypatch.setenv(JUDGE_MODEL_SETTING, " gemma3:12b ")
    monkeypatch.setenv(URL_SETTING, "http://192.168.1.5:11434/")
    monkeypatch.setenv(THINKING_SETTING, " Yes ")
    assert model_from_env() == "llava:13b"
    assert judge_model_from_env() == "gemma3:12b"
    assert ollama_url_from_env() == "http://192.168.1.5:11434"  # trailing / removed
    assert thinking_from_env() is True


def test_empty_judge_model_means_the_drawing_model(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(MODEL_SETTING, "llava:13b")
    monkeypatch.setenv(JUDGE_MODEL_SETTING, "")
    assert judge_model_from_env() == "llava:13b"


def test_settings_problem_names_the_bad_setting(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(THINKING_SETTING, "0")
    monkeypatch.setenv(PORT_SETTING, "")
    assert settings_problem() is None
    monkeypatch.setenv(PORT_SETTING, "abc")
    assert PORT_SETTING in (settings_problem() or "")
    monkeypatch.setenv(THINKING_SETTING, "flase")
    assert THINKING_SETTING in (settings_problem() or "")


def test_agents_server_always_gets_python_and_every_tool(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(ALLOW_PYTHON_SETTING, "0")
    monkeypatch.setenv(PROFILE_SETTING, LITE)
    monkeypatch.setenv(PORT_SETTING, "10009")
    env = server_environment()
    assert env[ALLOW_PYTHON_SETTING] == "1"  # the agent draws with execute_python
    assert env[PROFILE_SETTING] == FULL  # lite would remove tools the drawer uses
    assert env[PORT_SETTING] == "10009"  # the rest is passed on as it is


def test_a_lite_server_can_be_asked_for():
    # experiments/lite_trial.py starts the server as a chat app would, in lite.
    assert server_environment(profile=LITE)[PROFILE_SETTING] == LITE


# --- Loading ---


def test_settings_are_loaded(tmp_path: Path):
    environ: dict[str, str] = {}
    assert load_settings(write_env(tmp_path, EXAMPLE_FILE.read_text("utf-8")), environ) is None
    assert environ["GIMP_AGENT_MODEL"] == "qwen3-vl:8b-instruct"
    assert environ["GIMP_MCP_ACTIVITY_LOG"] == ""  # empty is allowed: the usual place


def test_terminal_value_wins_over_the_file(tmp_path: Path):
    environ = {"GIMP_AGENT_JUDGE_MODEL": "gemma3:12b"}  # typed in the terminal
    load_settings(write_env(tmp_path, EXAMPLE_FILE.read_text("utf-8")), environ)
    assert environ["GIMP_AGENT_JUDGE_MODEL"] == "gemma3:12b"
    assert environ["GIMP_AGENT_MODEL"] == "qwen3-vl:8b-instruct"  # the rest from the file


def test_fresh_settings_read_the_file_without_changing_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv(MODEL_SETTING, raising=False)
    env_file = write_env(tmp_path, EXAMPLE_FILE.read_text("utf-8").replace(DEFAULT_MODEL, "llava"))

    values = fresh_settings(env_file)

    assert model_from_env(values) == "llava"
    assert MODEL_SETTING not in os.environ  # the page's own environment stays clean
    env_file.write_text(env_file.read_text("utf-8").replace("llava", "gemma3"), encoding="utf-8")
    assert model_from_env(fresh_settings(env_file)) == "gemma3"  # an edit shows at once


def test_fresh_settings_without_a_file_raise_the_problem(tmp_path: Path):
    with pytest.raises(SettingsError, match=r"No .env"):
        fresh_settings(tmp_path / ".env")


def test_no_env_file_says_to_run_setup(tmp_path: Path):
    problem = load_settings(tmp_path / ".env", {})
    assert problem is not None
    assert "No .env" in problem
    assert "gimp-agent --setup" in problem


def test_every_line_is_required(tmp_path: Path):
    text = EXAMPLE_FILE.read_text("utf-8")
    text = text.replace("GIMP_AGENT_JUDGE_MODEL=qwen3-vl:8b-instruct\n", "")
    text = text.replace("GIMP_MCP_PORT=10008\n", "GIMP_MCP_PORT\n")  # no "=": like missing
    environ: dict[str, str] = {}

    problem = load_settings(write_env(tmp_path, text), environ)
    assert problem == (
        "Add GIMP_AGENT_JUDGE_MODEL, GIMP_MCP_PORT to .env "
        "(.env.example shows each one with its default)."
    )
    assert environ == {}  # nothing half-loaded


def test_setup_makes_the_env_file_once(tmp_path: Path):
    env_file = tmp_path / ".env"
    assert make_env_file(env_file, EXAMPLE_FILE) is True
    assert env_file.read_text("utf-8") == EXAMPLE_FILE.read_text("utf-8")

    env_file.write_text("GIMP_AGENT_MODEL=mine\n", encoding="utf-8")
    assert make_env_file(env_file, EXAMPLE_FILE) is False  # never overwrites your settings
    assert env_file.read_text("utf-8") == "GIMP_AGENT_MODEL=mine\n"


def test_defaults_point_at_the_repo_folder():
    assert ROOT.resolve() / ".env" == settings.ENV_FILE
    assert EXAMPLE_FILE.exists()
