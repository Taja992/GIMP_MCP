"""Checks that Ollama has the agent's model ready: big enough context, sees pictures, calls tools.

Plain code, no LLM: one request to Ollama's own API (/api/show), which lists what a
model can do, e.g. ["completion", "vision", "tools"]. Run before drawing, so a missing
or text-only model fails with a clear fix instead of a confusing error mid-drawing.

The agent runs a copy of the chosen model with a bigger context ("<model>-16k"), made
by `gimp-agent --setup`: Ollama's default context can be as small as 4,096 tokens, and
its OpenAI-style API ignores a context size sent with a request.
"""

import os
from dataclasses import dataclass

import httpx2

MODEL_SETTING = "GIMP_AGENT_MODEL"
JUDGE_MODEL_SETTING = "GIMP_AGENT_JUDGE_MODEL"  # empty: the drawing model judges too
DEFAULT_MODEL = "qwen3-vl:8b-instruct"  # sees pictures, calls tools, answers without thinking
URL_SETTING = "GIMP_AGENT_OLLAMA_URL"
DEFAULT_URL = "http://localhost:11434"  # Ollama's own address, without /v1
THINKING_SETTING = "GIMP_AGENT_THINKING"
ON_WORDS = {"1", "true", "yes", "on"}
TIMEOUT_SECONDS = 10
CONTEXT_TOKENS = 16384  # plenty for one draw step: a 512 px picture is ~256 tokens for Qwen3-VL
SETUP_COMMAND = "uv run --extra agent gimp-agent --setup"

# What a model must be able to do: Ollama's capability name -> why, in plain words.
Needs = dict[str, str]
NEEDED_CAPABILITIES: Needs = {  # the drawing model
    "vision": "see the GIMP preview pictures",
    "tools": "call the GIMP tools",
}
JUDGE_NEEDS: Needs = {"vision": NEEDED_CAPABILITIES["vision"]}  # the judge never calls tools


@dataclass(frozen=True)
class ModelCheck:
    """The result: is the model ready, and a message saying why (or how to fix it)."""

    ok: bool
    message: str


def model_from_env() -> str:
    """The Ollama model to use: GIMP_AGENT_MODEL, default qwen3-vl:8b-instruct."""
    return os.environ.get(MODEL_SETTING, "").strip() or DEFAULT_MODEL


def judge_model_from_env() -> str:
    """The Ollama model that judges: GIMP_AGENT_JUDGE_MODEL, default the drawing model."""
    return os.environ.get(JUDGE_MODEL_SETTING, "").strip() or model_from_env()


def models_from_env() -> list[tuple[str, Needs]]:
    """The models to set up and check, each with what it must do.

    The drawing model, plus the judge if it's a different model.
    """
    drawer, judge = model_from_env(), judge_model_from_env()
    if judge == drawer:
        return [(drawer, NEEDED_CAPABILITIES)]
    return [(drawer, NEEDED_CAPABILITIES), (judge, JUDGE_NEEDS)]


def ollama_url_from_env() -> str:
    """Ollama's address: GIMP_AGENT_OLLAMA_URL, default http://localhost:11434."""
    return (os.environ.get(URL_SETTING, "").strip() or DEFAULT_URL).rstrip("/")


def thinking_from_env() -> bool:
    """GIMP_AGENT_THINKING: let the model think before drawing and judging. Off unless 1/true/yes/on.

    Off by default: in a test the verdicts were the same, but thinking took 3-10x longer.
    """
    return os.environ.get(THINKING_SETTING, "").strip().lower() in ON_WORDS


def context_copy_name(model: str) -> str:
    """The name of the bigger-context copy --setup makes, e.g. "qwen3-vl:8b-instruct-16k".

    A name without a tag means ":latest" in Ollama, so "llava" -> "llava:latest-16k".
    Only the last part is checked for a tag: "host:5000/llava" has a port, not a tag.
    """
    has_tag = ":" in model.rsplit("/", 1)[-1]
    tagged = model if has_tag else f"{model}:latest"
    return f"{tagged}-{CONTEXT_TOKENS // 1024}k"


def cant_reach(ollama_url: str) -> ModelCheck:
    """The answer when Ollama isn't running (or isn't at that address)."""
    return ModelCheck(
        ok=False,
        message=f"Can't reach Ollama at {ollama_url}. Start the Ollama app "
        f"(or run `ollama serve`), or set {URL_SETTING} to its address.",
    )


def check_model(
    model: str,
    ollama_url: str,
    transport: httpx2.BaseTransport | None = None,
    needs: Needs = NEEDED_CAPABILITIES,
) -> ModelCheck:
    """Ask Ollama whether the copy of `model` is set up and can do what `needs` lists.

    Args:
        model: The chosen Ollama model, e.g. "qwen3-vl:8b-instruct" (not the -16k copy).
        ollama_url: Ollama's address, e.g. "http://localhost:11434".
        transport: Tests pass a fake one; None means real network requests.
        needs: What the model must do: NEEDED_CAPABILITIES to draw, JUDGE_NEEDS to judge.
    """
    copy = context_copy_name(model)
    try:
        with httpx2.Client(
            base_url=ollama_url, timeout=TIMEOUT_SECONDS, transport=transport
        ) as client:
            response = client.post("/api/show", json={"model": copy})
    except httpx2.TransportError:  # can't connect, or no answer in time
        return cant_reach(ollama_url)

    if response.status_code == 404:
        return ModelCheck(
            ok=False,
            message=f"{copy} isn't set up yet. Run `{SETUP_COMMAND}` "
            f"(it downloads {model} first if needed).",
        )
    if response.status_code != 200:
        return ModelCheck(
            ok=False,
            message=f"Ollama answered {response.status_code}: {response.text.strip()}",
        )

    capabilities = response.json().get("capabilities") or []
    missing = [why for name, why in needs.items() if name not in capabilities]
    if missing:
        return ModelCheck(
            ok=False,
            message=f"{model} can't {' or '.join(missing)}. Pick a model that can "
            f"(e.g. {DEFAULT_MODEL}) and run `{SETUP_COMMAND}`.",
        )
    return ModelCheck(
        ok=True,
        message=f"{copy} is ready: it can {' and '.join(needs.values())}, "
        f"with {CONTEXT_TOKENS} tokens of context.",
    )
