"""Gets the PydanticAI model objects that talk to Ollama ready.

Separate from model_check.py on purpose: the command imports model_check before it
knows PydanticAI is installed, so model_check must not import PydanticAI.
"""

from dataclasses import dataclass

from pydantic_ai.models import Model
from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.providers.ollama import OllamaProvider

from gimp_agent.model_check import check_model, context_copy_name, models_from_env
from gimp_agent.settings import judge_model_from_env, model_from_env, ollama_url_from_env


class ModelNotReadyError(Exception):
    """A model in .env isn't ready in Ollama; the message says how to fix it."""


@dataclass(frozen=True)
class Models:
    """The two parts the agent plays: the model that draws and the one that judges."""

    drawer: Model
    judge: Model  # the drawer's model too, unless GIMP_AGENT_JUDGE_MODEL names another


def ollama_model(model: str, ollama_url: str) -> OllamaModel:
    """The Ollama model, reached through Ollama's OpenAI-style API at <ollama_url>/v1.

    Args:
        model: Ollama model name, e.g. "qwen3-vl:8b".
        ollama_url: Ollama's own address, e.g. "http://localhost:11434" (no /v1).
    """
    return OllamaModel(model, provider=OllamaProvider(base_url=f"{ollama_url}/v1"))


def ready_models() -> Models:
    """Check the models from .env with Ollama, then build them (their bigger-context copies).

    Used by every run that drives GIMP (gimp-agent and its evaluation), so both start
    the same way.

    Raises:
        ModelNotReadyError: A model is missing or can't do its job (the message says why).
    """
    ollama_url = ollama_url_from_env()
    for name, needs in models_from_env():
        ready = check_model(name, ollama_url=ollama_url, needs=needs)
        if not ready.ok:
            raise ModelNotReadyError(ready.message)
    return Models(
        drawer=ollama_model(context_copy_name(model_from_env()), ollama_url),
        judge=ollama_model(context_copy_name(judge_model_from_env()), ollama_url),
    )
