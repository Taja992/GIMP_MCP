"""The gimp-agent command.

    uv run --extra agent gimp-agent --setup   # once: get the model ready
    uv run --extra agent gimp-agent --check   # is everything ready?

Its packages (PydanticAI) are optional, so plain server users don't download them:
if they're missing, the command says how to run it instead of failing on an import.
"""

import argparse
import importlib.util

from gimp_agent.model_check import check_model, model_from_env, ollama_url_from_env
from gimp_agent.setup import setup_model

INSTALL_HINT = (
    "gimp-agent needs its extra packages. Run it like this:\n"
    "  uv run --extra agent gimp-agent --setup"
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
    action = parser.add_mutually_exclusive_group()
    action.add_argument(
        "--setup",
        action="store_true",
        help="download the model if needed and make its bigger-context copy (run once)",
    )
    action.add_argument(
        "--check",
        action="store_true",
        help="check that the model is set up and can see pictures and call tools",
    )
    args = parser.parse_args(argv)

    if not extras_installed():
        print(INSTALL_HINT)
        return 1
    if args.setup:
        # flush: show each progress line at once, even when output goes to a file or pipe
        result = setup_model(
            model_from_env(), ollama_url_from_env(), lambda line: print(line, flush=True)
        )
    elif args.check:
        result = check_model(model_from_env(), ollama_url_from_env())
    else:
        parser.print_help()  # drawing comes in a later step
        return 0

    print(("OK: " if result.ok else "Problem: ") + result.message)
    return 0 if result.ok else 1
