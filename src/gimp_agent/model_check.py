"""Checks that Ollama has the agent's model, and that it can see pictures and call tools.

Plain code, no LLM: one request to Ollama's own API (/api/show), which lists what a
model can do, e.g. ["completion", "vision", "tools"]. Run before drawing, so a missing
or text-only model fails with a clear fix instead of a confusing error mid-drawing.
"""

import os
from dataclasses import dataclass

import httpx2

MODEL_SETTING = "GIMP_AGENT_MODEL"
DEFAULT_MODEL = "qwen3-vl:8b"  # sees pictures and calls tools; fits a 16 GB GPU (DECISIONS.md)
URL_SETTING = "GIMP_AGENT_OLLAMA_URL"
DEFAULT_URL = "http://localhost:11434"  # Ollama's own address, without /v1
THINKING_SETTING = "GIMP_AGENT_THINKING"
ON_WORDS = {"1", "true", "yes", "on"}
TIMEOUT_SECONDS = 10

# What the agent needs from the model: Ollama's capability name -> why, in plain words.
NEEDED_CAPABILITIES = {
    "vision": "see the GIMP preview pictures",
    "tools": "call the GIMP tools",
}


@dataclass(frozen=True)
class ModelCheck:
    """The result: is the model ready, and a message saying why (or how to fix it)."""

    ok: bool
    message: str


def model_from_env() -> str:
    """The Ollama model to use: GIMP_AGENT_MODEL, default qwen3-vl:8b."""
    return os.environ.get(MODEL_SETTING, "").strip() or DEFAULT_MODEL


def ollama_url_from_env() -> str:
    """Ollama's address: GIMP_AGENT_OLLAMA_URL, default http://localhost:11434."""
    return (os.environ.get(URL_SETTING, "").strip() or DEFAULT_URL).rstrip("/")


def thinking_from_env() -> bool:
    """GIMP_AGENT_THINKING: let the judge think before answering. Off unless 1/true/yes/on.

    Off by default: in a test the verdicts were the same, but thinking took 3-10x longer.
    """
    return os.environ.get(THINKING_SETTING, "").strip().lower() in ON_WORDS


def check_model(
    model: str, ollama_url: str, transport: httpx2.BaseTransport | None = None
) -> ModelCheck:
    """Ask Ollama whether `model` is installed and can see pictures and call tools.

    Args:
        model: Ollama model name, e.g. "qwen3-vl:8b".
        ollama_url: Ollama's address, e.g. "http://localhost:11434".
        transport: Tests pass a fake one; None means real network requests.
    """
    try:
        with httpx2.Client(
            base_url=ollama_url, timeout=TIMEOUT_SECONDS, transport=transport
        ) as client:
            response = client.post("/api/show", json={"model": model})
    except httpx2.TransportError:  # can't connect, or no answer in time
        return ModelCheck(
            ok=False,
            message=f"Can't reach Ollama at {ollama_url}. Start the Ollama app "
            f"(or run `ollama serve`), or set {URL_SETTING} to its address.",
        )

    if response.status_code == 404:
        return ModelCheck(
            ok=False,
            message=f"{model} isn't installed in Ollama. Run `ollama pull {model}`, "
            f"or set {MODEL_SETTING} to a model you have (see `ollama list`).",
        )
    if response.status_code != 200:
        return ModelCheck(
            ok=False,
            message=f"Ollama answered {response.status_code}: {response.text.strip()}",
        )

    capabilities = response.json().get("capabilities") or []
    missing = [why for name, why in NEEDED_CAPABILITIES.items() if name not in capabilities]
    if missing:
        return ModelCheck(
            ok=False,
            message=f"{model} can't {' or '.join(missing)}. Use a model that does both, "
            f"e.g. `ollama pull {DEFAULT_MODEL}`, and set {MODEL_SETTING} to it.",
        )
    return ModelCheck(
        ok=True,
        message=f"{model} is ready: it can {' and '.join(NEEDED_CAPABILITIES.values())}.",
    )
