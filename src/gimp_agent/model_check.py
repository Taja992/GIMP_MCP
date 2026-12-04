"""Checks that Ollama has the agent's model ready: big enough context, sees pictures, calls tools.

Plain code, no LLM: one request to Ollama's own API (/api/show), which lists what a
model can do, e.g. ["completion", "vision", "tools"]. Run before drawing, so a missing
or text-only model fails with a clear fix instead of a confusing error mid-drawing.

The agent runs a copy of the chosen model with a bigger context ("<model>-16k"), made
by `gimp-agent --setup`: Ollama's default context can be as small as 4,096 tokens, and
its OpenAI-style API ignores a context size sent with a request.
"""

from collections.abc import Callable
from dataclasses import dataclass

import httpx2

from gimp_agent.settings import (
    DEFAULT_MODEL,
    SETUP_COMMAND,
    URL_SETTING,
    judge_model_from_env,
    model_from_env,
)

TIMEOUT_SECONDS = 10
Report = Callable[[str], None]  # where progress lines go: print, or a list in tests
CONTEXT_TOKENS = 16384  # plenty for one draw step: a 512 px picture is ~256 tokens for Qwen3-VL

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


def models_from_env() -> list[tuple[str, Needs]]:
    """The models to set up and check (from the settings), each with what it must do.

    The drawing model, plus the judge if it's a different model.
    """
    drawer, judge = model_from_env(), judge_model_from_env()
    if judge == drawer:
        return [(drawer, NEEDED_CAPABILITIES)]
    return [(drawer, NEEDED_CAPABILITIES), (judge, JUDGE_NEEDS)]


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


def unexpected_answer(response: httpx2.Response) -> ModelCheck:
    """The answer when Ollama replies with something other than "found" or "not found"."""
    return ModelCheck(
        ok=False,
        message=f"Ollama answered {response.status_code}: {response.text.strip()}",
    )


def check_model(
    model: str,
    *,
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
        return unexpected_answer(response)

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
