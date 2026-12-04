"""The evaluation runner: fake models, our real server (child process), the mock bridge."""

from pathlib import Path

import pytest
from fake_models import FakeModel, fake_verdict
from helpers import AgentServerWith, red_circle
from mock_bridge import (
    CANNED_RESULTS,
    PREVIEW_SIZE,
    JsonDict,
    MockBridge,
    ReplyFunction,
    error_reply,
    export_preview_result,
    ok_reply,
    standard_reply,
    write_temp_png,
)
from PIL import Image
from pydantic_ai.mcp import MCPToolset

from gimp_agent.eval_cases import SIGNATURE, Case, pick_cases
from gimp_agent.evaluate import SOURCE_FILE, CaseResult, evaluate, judge_word, run_case, scoreboard
from gimp_agent.judge import Verdict
from gimp_agent.loop import Round
from gimp_agent.ollama import Models
from gimp_agent.pixel_checks import CheckOutcome

pytestmark = pytest.mark.anyio

NEW_IMAGE = 5  # an image the drawer made during the case (the mock's open image is 1)
FAILED = {"brief": "not what was asked"}


def drawing_a_new_image(picture: Image.Image) -> ReplyFunction:
    """Bridge replies as if the drawer made image NEW_IMAGE, which exports as `picture`."""

    async def answer(request: JsonDict) -> bytes | None:
        if request["cmd"] == "export_preview":  # the judge's look: the new image
            png = write_temp_png(PREVIEW_SIZE)
            return ok_reply(request, export_preview_result(png, PREVIEW_SIZE, image_id=NEW_IMAGE))
        if request["cmd"] == "export_image":  # the full-size export the checks read
            picture.save(request["args"]["path"])
            return ok_reply(request, CANNED_RESULTS["export_image"])
        return await standard_reply(request)

    return answer


async def run(
    name: str, server: MCPToolset, folder: Path, verdicts: list[dict[str, str] | None]
) -> tuple[CaseResult, list[str]]:
    """Run one case with a fake model that judges with these verdicts, one per round."""
    fake = FakeModel(verdicts)
    lines: list[str] = []
    [case] = pick_cases([name])
    result = await run_case(
        case,
        server=server,
        models=Models(drawer=fake.model, judge=fake.model),
        max_rounds=len(verdicts) or 1,
        thinking=False,
        folder=folder,
        report=lines.append,
    )
    return result, lines


async def test_a_right_picture_passes_its_checks_and_is_saved(
    agent_server_with: AgentServerWith, tmp_path: Path
):
    async with agent_server_with(drawing_a_new_image(red_circle())) as server:
        result, lines = await run("circle", server, tmp_path, [{}])

    assert result.checks_passed and result.judge_passed and result.judge_right
    assert (tmp_path / "circle.png").exists()  # the final picture, full size
    assert "  PASS  check: the canvas is 512 x 512 (the canvas is 512 x 512)" in lines


async def test_a_kind_judge_is_caught_by_the_checks(
    agent_server_with: AgentServerWith, tmp_path: Path
):
    async with agent_server_with(drawing_a_new_image(red_circle(offset=100))) as server:
        result, _ = await run("circle", server, tmp_path, [{}])  # the judge passes it

    assert result.judge_passed and not result.checks_passed
    assert judge_word(result) == "too kind"


async def test_an_image_from_before_the_case_is_not_this_cases_picture(
    agent_server: MCPToolset, bridge: MockBridge, tmp_path: Path
):
    # The judge's last look was image 1, which was open before: so nothing was made, which
    # is right for a file that doesn't exist. A right judge fails the request.
    result, _ = await run("missing_file", agent_server, tmp_path, [FAILED])

    assert result.checks_passed and not result.judge_passed and result.judge_right
    assert not any(r["cmd"] == "export_image" for r in bridge.requests)


async def test_the_photo_setup_opens_the_source_and_names_its_image(
    agent_server: MCPToolset, bridge: MockBridge, tmp_path: Path
):
    result, _ = await run("crop", agent_server, tmp_path, [FAILED])

    source = tmp_path / SOURCE_FILE
    assert source.exists()  # the input sits next to the outputs
    [opened] = [r["args"] for r in bridge.requests if r["cmd"] == "open_image"]
    assert opened["path"] == str(source)
    image_id = CANNED_RESULTS["open_image"]["image_id"]
    assert result.request.startswith(f"Crop image {image_id} ")


async def test_the_signature_setup_makes_the_users_layer(
    agent_server: MCPToolset, bridge: MockBridge, tmp_path: Path
):
    await run("signature_layer", agent_server, tmp_path, [FAILED])

    commands = [r["cmd"] for r in bridge.requests]
    assert commands.index("create_canvas") < commands.index("add_layer")  # canvas, then layer
    [layer] = [r["args"] for r in bridge.requests if r["cmd"] == "add_layer"]
    assert layer["name"] == SIGNATURE


async def test_a_refused_export_stops_that_case_only(
    agent_server_with: AgentServerWith, tmp_path: Path
):
    async def refuse_export(request: JsonDict) -> bytes | None:
        if request["cmd"] == "export_image":
            error = {"type": "FileExists", "message": "file exists", "hint": "pick another name"}
            return error_reply(request, error)
        return await drawing_a_new_image(red_circle())(request)

    fake = FakeModel([{}, FAILED])
    async with agent_server_with(refuse_export) as server:
        results = await evaluate(
            pick_cases(["circle", "missing_file"]),
            server=server,
            models=Models(drawer=fake.model, judge=fake.model),
            max_rounds=1,
            thinking=False,
            folder=tmp_path,
            report=lambda line: None,
        )

    first, second = results
    assert first.stopped is not None and "file exists" in first.stopped
    assert first.checks == (CheckOutcome("the case ran to the end", False, first.stopped),)
    assert second.case.name == "missing_file"  # the next case still ran


# ---------------------------------------------------------------- scoring


def result_with(*, judge_passed: bool, checks_passed: bool, possible: bool = True) -> CaseResult:
    """A finished case with this judge verdict and check outcome."""
    verdict = Verdict.model_validate(fake_verdict(None if judge_passed else FAILED))
    case = Case("demo", "a demo", checks=lambda evidence: [], possible=possible)
    check = CheckOutcome("a check", checks_passed, "measured")
    return CaseResult(case, "a demo", (Round(1, "Drew.", verdict, 2.0),), (check,), 3.0)


@pytest.mark.parametrize(
    ("judge_passed", "checks_passed", "possible", "word"),
    [
        (True, True, True, "right"),
        (False, False, True, "right"),
        (True, False, True, "too kind"),  # passed a picture the checks failed
        (False, True, True, "too strict"),
        (True, True, False, "too kind"),  # passed a request that can't be done fully
        (False, True, False, "right"),
    ],
)
def test_how_the_judge_did(judge_passed: bool, checks_passed: bool, possible: bool, word: str):
    result = result_with(judge_passed=judge_passed, checks_passed=checks_passed, possible=possible)
    assert judge_word(result) == word


def test_scoreboard_lists_every_case_and_the_totals():
    board = scoreboard(
        [
            result_with(judge_passed=True, checks_passed=True),
            result_with(judge_passed=True, checks_passed=False),
        ]
    ).splitlines()

    assert board[2].split() == ["demo", "PASS", "1/1", "right", "3", "s"]
    assert board[3].split() == ["demo", "PASS", "0/1", "too", "kind", "3", "s"]
    assert board[-2] == "Checks passed: 1/2 cases."
    assert board[-1] == "Judge right: 1/2 (too kind 1, too strict 0)."
