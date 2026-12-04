"""The gimp-agent command.

    uv run --extra agent gimp-agent --setup                # once: get the model ready
    uv run --extra agent gimp-agent --check                # is everything ready?
    uv run --extra agent gimp-agent "a red circle on white"  # draw, check, fix
    uv run --extra agent gimp-agent --eval [--case circle,crop]  # the fixed test cases
    uv run --extra agent gimp-agent --report eval_results/<run>  # rebuild use_cases.md

Its packages (PydanticAI) are optional, so plain server users don't download them:
if they're missing, the command says how to run it instead of failing on an import.
Settings come from `.env` in the repo folder (see settings.py); --setup makes it.
"""

import argparse
import asyncio
import importlib.util
from pathlib import Path

from gimp_agent.model_check import check_model, models_from_env
from gimp_agent.settings import (
    load_settings,
    make_env_file,
    ollama_url_from_env,
    settings_problem,
)
from gimp_agent.setup import setup_model

INSTALL_HINT = (
    "gimp-agent needs its extra packages. Run it like this:\n"
    "  uv run --extra agent gimp-agent --setup"
)


def extras_installed() -> bool:
    """True if the `agent` extra is installed (looks for PydanticAI without importing it)."""
    return importlib.util.find_spec("pydantic_ai") is not None


def run_request(request: str) -> int:
    """Draw `request` in GIMP with the review loop; returns the exit code.

    Imported here, not at the top: loop.py needs PydanticAI, and this file must start
    without it so it can print INSTALL_HINT (test_cli.py checks this).
    """
    from gimp_agent.loop import drive  # lazy on purpose, see above

    return asyncio.run(drive(request))


def run_eval(case_names: list[str] | None) -> int:
    """Run the fixed test cases (all, or the named ones); returns the exit code.

    Imported lazily for the same reason as run_request.
    """
    from gimp_agent.evaluate import run_eval as evaluate_cases  # lazy on purpose, see above

    return asyncio.run(evaluate_cases(case_names))


def run_report(folder: Path) -> int:
    """Rebuild use_cases.md from a run folder's saved results; returns the exit code.

    Imported lazily for the same reason as run_request. Needs no models and no GIMP.
    """
    from gimp_agent.eval_report import write_use_cases  # lazy on purpose, see above
    from gimp_agent.eval_results import ResultsError

    try:
        print(f"Wrote {write_use_cases(folder)}")
    except ResultsError as error:
        print(f"Problem: {error}")
        return 1
    return 0


def case_list(text: str) -> list[str]:
    """Turn --case's text into names: "circle, crop" -> ["circle", "crop"]."""
    return [name.strip() for name in text.split(",") if name.strip()]


def main(argv: list[str] | None = None) -> int:
    """Run the command; the return value is the exit code (0 = all good).

    Args:
        argv: Command-line arguments; None means the real ones (tests pass a list).
    """
    parser = argparse.ArgumentParser(
        prog="gimp-agent",
        description="Ollama agent that draws in GIMP and checks its own work.",
    )
    # One mode at a time (a request, --setup, --check, --eval, --report): argparse refuses two.
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("request", nargs="?", help='what to make, e.g. "a red circle on white"')
    modes.add_argument(
        "--setup",
        action="store_true",
        help="download the models if needed and make their bigger-context copies (run once)",
    )
    modes.add_argument(
        "--check",
        action="store_true",
        help="check that the models are set up and can do their jobs",
    )
    modes.add_argument(
        "--eval",
        action="store_true",
        help="run the fixed test cases and score each one (needs GIMP and Ollama)",
    )
    modes.add_argument(
        "--report",
        type=Path,
        metavar="FOLDER",
        help="rebuild use_cases.md from an --eval run's folder (no GIMP or models needed)",
    )
    parser.add_argument(
        "--case",
        type=case_list,
        metavar="NAMES",
        help="with --eval: only these cases, comma-separated, e.g. circle,crop",
    )
    args = parser.parse_args(argv)
    if args.case and not args.eval:
        parser.error("--case only works with --eval")  # exits with code 2, like other misuse

    if not extras_installed():
        print(INSTALL_HINT)
        return 1
    if args.report:  # reads saved files only: no .env needed
        return run_report(args.report)
    if not (args.request or args.setup or args.check or args.eval):
        parser.print_help()
        return 0

    if args.setup and make_env_file():
        print("Made .env from .env.example: your gimp-agent settings live there.")
    problem = load_settings() or settings_problem()
    if problem:
        print(f"Problem: {problem}")
        return 1
    if args.request:
        return run_request(args.request)
    if args.eval:
        return run_eval(args.case)

    ollama_url = ollama_url_from_env()
    all_ok = True
    for model, needs in models_from_env():  # the drawer, plus a separate judge if set
        if args.setup:
            # flush: show each progress line at once, even when output goes to a file or pipe
            result = setup_model(
                model,
                ollama_url=ollama_url,
                report=lambda line: print(line, flush=True),
                needs=needs,
            )
        else:
            result = check_model(model, ollama_url=ollama_url, needs=needs)
        print(("OK: " if result.ok else "Problem: ") + result.message)
        all_ok = all_ok and result.ok
    return 0 if all_ok else 1


if __name__ == "__main__":  # `python -m gimp_agent.cli`: how the live page starts a run
    raise SystemExit(main())
