"""Builds the PydanticAI model object that talks to Ollama.

Separate from model_check.py on purpose: the command imports model_check before it
knows PydanticAI is installed, so model_check must not import PydanticAI.
"""

from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.providers.ollama import OllamaProvider


def ollama_model(model: str, ollama_url: str) -> OllamaModel:
    """The Ollama model, reached through Ollama's OpenAI-style API at <ollama_url>/v1.

    Args:
        model: Ollama model name, e.g. "qwen3-vl:8b".
        ollama_url: Ollama's own address, e.g. "http://localhost:11434" (no /v1).
    """
    return OllamaModel(model, provider=OllamaProvider(base_url=f"{ollama_url}/v1"))
