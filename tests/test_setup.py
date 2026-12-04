"""gimp-agent --setup against a fake Ollama: download if needed, make the -16k copy."""

import httpx2
from fake_ollama import VISION_MODEL, FakeOllama, unreachable

from gimp_agent.model_check import CONTEXT_TOKENS
from gimp_agent.settings import DEFAULT_URL
from gimp_agent.setup import setup_model

MODEL = "qwen3-vl:8b-instruct"
COPY = "qwen3-vl:8b-instruct-16k"


def run_setup(ollama: FakeOllama, model: str = MODEL):
    """Run setup against the fake; return the result, the progress lines and the paths asked."""
    lines: list[str] = []
    result = setup_model(
        model, ollama_url=DEFAULT_URL, report=lines.append, transport=ollama.transport
    )
    return result, lines, [path for path, _ in ollama.requests]


def test_installed_model_gets_its_copy_without_downloading():
    ollama = FakeOllama({MODEL: VISION_MODEL})
    result, _, paths = run_setup(ollama)

    assert result.ok
    assert paths == ["/api/show", "/api/create", "/api/show"]  # last one: the check of the copy
    create = next(body for path, body in ollama.requests if path == "/api/create")
    assert create == {
        "model": COPY,
        "from": MODEL,
        "parameters": {"num_ctx": CONTEXT_TOKENS},
        "stream": False,
    }


def test_missing_model_is_downloaded_with_progress_first():
    ollama = FakeOllama(downloadable={MODEL: VISION_MODEL})
    result, lines, paths = run_setup(ollama)

    assert result.ok
    assert paths == ["/api/show", "/api/pull", "/api/create", "/api/show"]
    assert lines[0] == f"Downloading {MODEL}..."
    assert "    0%" in lines
    assert "    30%" in lines  # 35% completed: reported in 10% steps
    assert "    100%" in lines
    assert lines[-1].startswith(f"Making {COPY}")


def test_unknown_model_gives_ollamas_error_and_makes_no_copy():
    ollama = FakeOllama()
    result, _, paths = run_setup(ollama, "no-such-model:1b")

    assert not result.ok
    assert "couldn't download no-such-model:1b" in result.message
    assert "file does not exist" in result.message
    assert "/api/create" not in paths


def test_a_sick_ollama_is_not_taken_for_an_installed_model():
    # Only 404 used to mean "not installed": a 500 skipped the download and failed later.
    ollama = FakeOllama(broken={"/api/show": httpx2.Response(500, text="model store busy")})
    result, _, paths = run_setup(ollama)

    assert not result.ok
    assert result.message == "Ollama answered 500: model store busy"
    assert paths == ["/api/show"]  # no download, no copy


def test_a_download_reply_that_isnt_json_is_a_clear_error():
    # A line that isn't JSON (an error page) used to crash --setup with a traceback.
    error_page = httpx2.Response(500, text="Internal Server Error")
    ollama = FakeOllama(downloadable={MODEL: VISION_MODEL}, broken={"/api/pull": error_page})
    result, _, paths = run_setup(ollama)

    assert not result.ok
    assert f"couldn't download {MODEL}: it answered 500 with 'Internal Server Error'" in (
        result.message
    )
    assert "/api/create" not in paths


def test_ollama_not_running():
    result = setup_model(MODEL, ollama_url=DEFAULT_URL, report=print, transport=unreachable())
    assert not result.ok
    assert "Can't reach Ollama" in result.message
