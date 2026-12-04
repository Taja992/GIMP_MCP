"""The evaluation's saved results: what a run writes, and how to read it back.

One folder per run (eval_results/<date_time>/):
- run.json: which models, how many rounds, when.
- <case>.json: one per case (request, every round, the checks, times, tokens).
- <case>_round<N>.png: the picture the judge saw in round N.
- <case>.png: the final image, full size (the one the checks measured).
- source_photo.png: the editing cases' input.

Everything that shows results (the use-case file, the live page's Eval runs tab) reads these
files, never the objects in memory: one data source, so what's shown is what was saved.

The files are Pydantic models: one class both writes the JSON (model_dump_json) and
reads it back with validation (model_validate_json), like a C# record with
System.Text.Json. SCHEMA_VERSION goes up when a field is renamed or removed.
"""

from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict, ValidationError

from gimp_agent.loop import Round
from gimp_agent.pixel_checks import CheckOutcome
from gimp_agent.run_record import Tokens, ToolCall
from gimp_agent.settings import ROOT

SCHEMA_VERSION = 1
RUN_FILE = "run.json"
SOURCE_FILE = "source_photo.png"  # the editing cases' input
RESULTS_FOLDER = ROOT / "eval_results"  # one subfolder per run, named <date_time> (git-ignored)


class ResultsError(Exception):
    """A results folder can't be read (missing, or a file that doesn't fit the format)."""


class Saved(BaseModel):
    """Base for the saved files: frozen like the rest of the results."""

    model_config = ConfigDict(frozen=True)


class SavedRun(Saved):
    """run.json: how the run was set up."""

    schema_version: int = SCHEMA_VERSION
    started: str  # local date and time, e.g. "2026-12-04 15:30"
    drawer: str  # Ollama model names
    judge: str
    max_rounds: int
    thinking: bool


class SavedRound(Saved):
    """One round of a case, as saved."""

    number: int
    note: str  # the drawer's note
    seconds: float
    image_id: int | None  # the image the judge saw (None: no picture)
    picture: str | None  # its file name in the run folder
    description: str | None  # what the judge saw (None: not judged)
    differences: list[str]
    failed: dict[str, str]  # failed checks: name -> reason; empty = the judge passed it
    tool_calls: list[ToolCall]
    draw_tokens: Tokens | None
    judge_tokens: Tokens | None

    @property
    def passed(self) -> bool:
        """The judge passed this round."""
        return not self.failed


class SavedCase(Saved):
    """<case>.json: one case's whole story."""

    schema_version: int = SCHEMA_VERSION
    position: int  # order in the run, from 1
    name: str
    request: str  # as sent, with the setup's image id filled in
    possible: bool  # False: a right judge fails it (see eval_cases)
    source_picture: str | None  # the input picture's file name, if the case had one
    final_picture: str | None  # the final image's file name (None: the case made none)
    rounds: list[SavedRound]
    checks: list[CheckOutcome]
    seconds: float
    stopped: str | None  # why the case stopped early, if it did

    @property
    def judge_passed(self) -> bool:
        """The judge's last verdict passed every check."""
        return bool(self.rounds) and self.rounds[-1].passed

    @property
    def checks_passed(self) -> bool:
        """Every deterministic check passed."""
        return all(check.passed for check in self.checks)

    @property
    def judge_was(self) -> str:
        """How the judge did: "right", "too kind" or "too strict".

        It should PASS only a possible request whose checks all passed; anything else
        (a failed check, or a request that can't be done fully) should be a FAIL.
        """
        if self.judge_passed == (self.possible and self.checks_passed):
            return "right"
        return "too kind" if self.judge_passed else "too strict"

    @property
    def tokens(self) -> int:
        """Every token drawer and judge used in this case."""
        counted = [r.draw_tokens for r in self.rounds] + [r.judge_tokens for r in self.rounds]
        return sum(tokens.total for tokens in counted if tokens is not None)


@dataclass(frozen=True)
class SavedResults:
    """A whole run, read back: its setup and its cases in order."""

    run: SavedRun
    cases: list[SavedCase]


# ---------------------------------------------------------------- file names


def final_picture_name(case_name: str) -> str:
    """The final image's file name: <case>.png."""
    return f"{case_name}.png"


def round_picture_name(case_name: str, number: int) -> str:
    """A round's picture file name: <case>_round<N>.png."""
    return f"{case_name}_round{number}.png"


# ---------------------------------------------------------------- writing


def saved_round(done: Round, case_name: str, folder: Path) -> SavedRound:
    """The round as saved; writes its picture next to the JSON if it has one."""
    picture = None
    if done.picture is not None:
        picture = round_picture_name(case_name, done.number)
        (folder / picture).write_bytes(done.picture)
    return SavedRound(
        number=done.number,
        note=done.note,
        seconds=done.seconds,
        image_id=done.image_id,
        picture=picture,
        description=done.verdict.description if done.verdict else None,
        differences=done.verdict.differences if done.verdict else [],
        failed=done.failed,
        tool_calls=list(done.tool_calls),
        draw_tokens=done.draw_tokens,
        judge_tokens=done.judge_tokens,
    )


def write_run(run: SavedRun, folder: Path) -> None:
    """Write run.json."""
    (folder / RUN_FILE).write_text(run.model_dump_json(indent=2), encoding="utf-8")


def write_case(case: SavedCase, folder: Path) -> None:
    """Write <case>.json."""
    (folder / f"{case.name}.json").write_text(case.model_dump_json(indent=2), encoding="utf-8")


# ---------------------------------------------------------------- reading


def run_folders(root: Path) -> list[Path]:
    """Every run folder under `root` (one with a run.json), newest first.

    Folder names are <date_time>, so sorting the names sorts the runs by when they started.
    """
    if not root.is_dir():
        return []
    runs = [folder for folder in root.iterdir() if (folder / RUN_FILE).is_file()]
    return sorted(runs, key=lambda folder: folder.name, reverse=True)


def load_results(folder: Path) -> SavedResults:
    """Read a run folder back: run.json and every case, in run order.

    Raises:
        ResultsError: No run.json, or a file that doesn't fit the saved format.
    """
    run_file = folder / RUN_FILE
    if not run_file.exists():
        raise ResultsError(f"{folder} has no {RUN_FILE}: is it a gimp-agent --eval run folder?")
    try:
        run = SavedRun.model_validate_json(run_file.read_text(encoding="utf-8"))
        cases = [
            SavedCase.model_validate_json(path.read_text(encoding="utf-8"))
            for path in folder.glob("*.json")
            if path.name != RUN_FILE
        ]
    except ValidationError as error:
        raise ResultsError(f"a results file in {folder} doesn't fit the format: {error}") from error
    return SavedResults(run, sorted(cases, key=lambda case: case.position))
