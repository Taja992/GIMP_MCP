"""The gimp-agent command. `uv run --extra agent gimp-agent --check` checks the model.

Its packages (PydanticAI) are optional, so plain server users don't download them:
if they're missing, the command says how to run it instead of failing on an import.
"""

import argparse
import importlib.util

from gimp_agent.model_check import check_model, model_from_env, ollama_url_from_env

INSTALL_HINT = (
    "gimp-agent needs its extra packages. Run it like this:\n"
    "  uv run --extra agent gimp-agent --check"
)


def extras_installed() -> bool:
    """True if the `agent` extra is installed (looks for PydanticAI without importing it)."""
    return importlib.util.find_spec("pydantic_ai") is not None


def main(argv: list[str] | None = None) -> int:
    """Run the command; the return value is the exit code (0 = all good).

    Args:
        argv: Command-line arguments; None means the real ones (tests pass a list).
    """
    parser = argparse.ArgumentParser(
        prog="gimp-agent",
        description="Ollama agent that draws in GIMP and checks its own work.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="check that Ollama has the model and it can see pictures and call tools",
    )
    args = parser.parse_args(argv)

    if not extras_installed():
        print(INSTALL_HINT)
        return 1
    if not args.check:
        parser.print_help()  # drawing comes in a later step; --check is all there is
        return 0

    result = check_model(model_from_env(), ollama_url_from_env())
    print(("OK: " if result.ok else "Problem: ") + result.message)
    return 0 if result.ok else 1
