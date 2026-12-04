"""The model check, against a fake Ollama: no Ollama needed."""

import pytest
from fake_ollama import VISION_MODEL, FakeOllama, unreachable

from gimp_agent.model_check import (
    JUDGE_NEEDS,
    NEEDED_CAPABILITIES,
    check_model,
    context_copy_name,
    models_from_env,
)
from gimp_agent.settings import (
    DEFAULT_MODEL,
    DEFAULT_URL,
    JUDGE_MODEL_SETTING,
    MODEL_SETTING,
)


def test_set_up_model_with_vision_and_tools_is_ready():
    ollama = FakeOllama({"qwen3-vl:8b-instruct-16k": VISION_MODEL})
    result = check_model("qwen3-vl:8b-instruct", ollama_url=DEFAULT_URL, transport=ollama.transport)
    assert result.ok
    assert "qwen3-vl:8b-instruct-16k is ready" in result.message
    assert ollama.requests == [("/api/show", {"model": "qwen3-vl:8b-instruct-16k"})]


def test_model_without_its_copy_says_to_run_setup():
    ollama = FakeOllama({"qwen3-vl:8b-instruct": VISION_MODEL})  # base only, no -16k copy
    result = check_model("qwen3-vl:8b-instruct", ollama_url=DEFAULT_URL, transport=ollama.transport)
    assert not result.ok
    assert "isn't set up yet" in result.message
    assert "gimp-agent --setup" in result.message


def test_text_only_model_is_refused():
    ollama = FakeOllama({"qwen2.5:7b-instruct-16k": ["completion", "tools"]})
    result = check_model("qwen2.5:7b-instruct", ollama_url=DEFAULT_URL, transport=ollama.transport)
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
    result = check_model(DEFAULT_MODEL, ollama_url=DEFAULT_URL, transport=unreachable())
    assert not result.ok
    assert "Can't reach Ollama" in result.message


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
    result = check_model(
        "gemma3:12b", ollama_url=DEFAULT_URL, transport=ollama.transport, needs=JUDGE_NEEDS
    )
    assert result.ok
    assert "call the GIMP tools" not in result.message
