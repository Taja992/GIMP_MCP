"""ready_models: the Ollama check before any run, with the check itself faked."""

import pytest

from gimp_agent import ollama
from gimp_agent.model_check import ModelCheck
from gimp_agent.ollama import ModelNotReadyError, ready_models
from gimp_agent.settings import JUDGE_MODEL_SETTING, MODEL_SETTING


@pytest.fixture(autouse=True)
def models_in_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """One model for both parts, as .env.example has it."""
    monkeypatch.setenv(MODEL_SETTING, "qwen3-vl:8b-instruct")
    monkeypatch.setenv(JUDGE_MODEL_SETTING, "")


def test_ready_models_runs_the_bigger_context_copies(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        ollama, "check_model", lambda model, *, ollama_url, needs: ModelCheck(True, "ready")
    )
    models = ready_models()
    assert models.drawer.model_name == "qwen3-vl:8b-instruct-16k"
    assert models.judge.model_name == "qwen3-vl:8b-instruct-16k"  # no judge set: the drawer judges


def test_a_model_that_isnt_ready_stops_with_the_checks_message(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        ollama,
        "check_model",
        lambda model, *, ollama_url, needs: ModelCheck(False, "run gimp-agent --setup"),
    )
    with pytest.raises(ModelNotReadyError, match="run gimp-agent --setup"):
        ready_models()
