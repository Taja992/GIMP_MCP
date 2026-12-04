"""Whether gimp-agent can run from the page (gimp_viewer/readiness.py): fake Ollama, fake GPU."""

from pathlib import Path

import pytest
from fake_ollama import MODEL_FILE_BYTES, QWEN3_VL_CONTEXT_BYTES, VISION_MODEL, FakeOllama

from gimp_agent.model_check import ModelMemory
from gimp_agent.settings import JUDGE_MODEL_SETTING
from gimp_viewer.gpu import GpuMemory
from gimp_viewer.readiness import (
    GIB,
    Fit,
    Readiness,
    check_readiness,
    gigabytes,
    gpu_text,
    need_text,
)

COPY = "qwen3-vl:8b-instruct-16k"
ESTIMATE = MODEL_FILE_BYTES + QWEN3_VL_CONTEXT_BYTES  # about 8.0 GB
BIG_GPU = GpuMemory(used=4 * GIB, total=16 * GIB)
FULL_GPU = GpuMemory(used=14 * GIB, total=16 * GIB)


def ready_with(gpu: GpuMemory | None, *memory: ModelMemory, models: int = 1) -> Readiness:
    return Readiness([f"model{n}" for n in range(models)], None, list(memory), gpu)


def test_the_models_from_env_are_checked_and_sized(env_file: Path):
    ready = check_readiness(
        env_file=env_file,
        transport=FakeOllama({COPY: VISION_MODEL}).transport,
        gpu_reader=lambda: BIG_GPU,
    )

    assert ready.models == ["qwen3-vl:8b-instruct"]
    assert ready.problem is None
    assert ready.needed == ESTIMATE and ready.fit is Fit.FITS


def test_an_edited_env_file_shows_its_judge_too(env_file: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv(JUDGE_MODEL_SETTING)  # the file decides, not the test's environment
    text = env_file.read_text("utf-8")
    env_file.write_text(
        text.replace(
            f"{JUDGE_MODEL_SETTING}=qwen3-vl:8b-instruct", f"{JUDGE_MODEL_SETTING}=gemma3:12b"
        ),
        encoding="utf-8",
    )
    ollama = FakeOllama({COPY: VISION_MODEL, "gemma3:12b-16k": ["completion", "vision"]})

    ready = check_readiness(env_file=env_file, transport=ollama.transport, gpu_reader=lambda: None)

    assert ready.models == ["qwen3-vl:8b-instruct", "gemma3:12b"]
    assert ready.needed == 2 * ESTIMATE  # both counted


def test_a_model_that_is_not_set_up_turns_drawing_off(env_file: Path):
    ollama = FakeOllama({"qwen3-vl:8b-instruct": VISION_MODEL})  # no -16k copy

    ready = check_readiness(
        env_file=env_file, transport=ollama.transport, gpu_reader=lambda: BIG_GPU
    )

    assert ready.problem is not None and "--setup" in ready.problem
    assert ready.fit is Fit.UNKNOWN


def test_no_env_file_turns_drawing_off(tmp_path: Path):
    ready = check_readiness(env_file=tmp_path / ".env", gpu_reader=lambda: BIG_GPU)

    assert ready.problem is not None and "No .env" in ready.problem
    assert ready.gpu == BIG_GPU  # the GPU line still shows


def test_too_little_free_memory_is_tight():
    assert ready_with(FULL_GPU, ModelMemory(COPY, ESTIMATE, loaded=False)).fit is Fit.TIGHT


def test_a_loaded_model_already_has_its_memory():
    """Ollama's loaded model is part of 'used': it doesn't need room a second time."""
    loaded = ModelMemory(COPY, 10 * GIB, loaded=True)

    assert ready_with(FULL_GPU, loaded).fit is Fit.FITS


def test_without_a_gpu_reading_or_a_size_the_fit_is_unknown():
    assert ready_with(None, ModelMemory(COPY, ESTIMATE, loaded=False)).fit is Fit.UNKNOWN
    assert ready_with(BIG_GPU, models=1).fit is Fit.UNKNOWN  # Ollama gave no size


def test_the_lines_read_like_task_manager():
    assert gigabytes(8 * GIB) == "8.0 GB"
    assert gpu_text(BIG_GPU) == "GPU: 4.0 GB / 16.0 GB used"
    assert gpu_text(GpuMemory(GIB, 2 * GIB, shared=True)).startswith("Shared memory")
    assert gpu_text(None).startswith("GPU use unknown")
    assert need_text(ready_with(BIG_GPU, ModelMemory(COPY, 8 * GIB, loaded=False))) == (
        "needs ≈ 8.0 GB"
    )
    assert need_text(ready_with(BIG_GPU, ModelMemory(COPY, 8 * GIB, loaded=True))) == (
        "uses 8.0 GB (loaded now)"
    )
