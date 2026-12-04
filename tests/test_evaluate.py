"""The evaluation runner: fake models, our real server (child process), the mock bridge."""

from pathlib import Path

import pytest
from fake_models import FakeModel
from fake_results import RUN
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

from gimp_agent.eval_cases import SIGNATURE, pick_cases
from gimp_agent.eval_results import SOURCE_FILE, SavedCase, load_results, write_run
from gimp_agent.evaluate import EvalRun, evaluate, run_case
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


def eval_run(
    server: MCPToolset, folder: Path, fake: FakeModel, max_rounds: int, lines: list[str]
) -> EvalRun:
    """An EvalRun with the fake as drawer and judge, reporting into `lines`."""
    return EvalRun(
        server=server,
        models=Models(drawer=fake.model, judge=fake.model),
        max_rounds=max_rounds,
        thinking=False,
        folder=folder,
        report=lines.append,
    )


async def run(
    name: str, server: MCPToolset, folder: Path, verdicts: list[dict[str, str] | None]
) -> tuple[SavedCase, list[str]]:
    """Run one case with a fake model that judges with these verdicts, one per round."""
    lines: list[str] = []
    [case] = pick_cases([name])
    run_settings = eval_run(server, folder, FakeModel(verdicts), len(verdicts) or 1, lines)
    return await run_case(case, 1, run_settings), lines


async def test_a_right_picture_passes_its_checks_and_is_saved(
    agent_server_with: AgentServerWith, tmp_path: Path
):
    async with agent_server_with(drawing_a_new_image(red_circle())) as server:
        result, lines = await run("circle", server, tmp_path, [{}])

    assert result.checks_passed and result.judge_passed and result.judge_was == "right"
    assert result.final_picture == "circle.png"
    assert (tmp_path / "circle.png").exists()  # the final picture, full size
    assert "  PASS  check: the canvas is 512 x 512 (the canvas is 512 x 512)" in lines


async def test_each_case_is_saved_with_its_round_pictures_as_it_finishes(
    agent_server_with: AgentServerWith, tmp_path: Path
):
    write_run(RUN, tmp_path)
    async with agent_server_with(drawing_a_new_image(red_circle())) as server:
        result, _ = await run("circle", server, tmp_path, [FAILED, {}])

    assert [r.picture for r in result.rounds] == ["circle_round1.png", "circle_round2.png"]
    assert (tmp_path / "circle_round1.png").read_bytes().startswith(b"\x89PNG")
    assert load_results(tmp_path).cases == [result]  # the JSON holds everything shown


async def test_a_kind_judge_is_caught_by_the_checks(
    agent_server_with: AgentServerWith, tmp_path: Path
):
    async with agent_server_with(drawing_a_new_image(red_circle(offset=100))) as server:
        result, _ = await run("circle", server, tmp_path, [{}])  # the judge passes it

    assert result.judge_passed and not result.checks_passed
    assert result.judge_was == "too kind"


async def test_an_image_from_before_the_case_is_not_this_cases_picture(
    agent_server: MCPToolset, bridge: MockBridge, tmp_path: Path
):
    # The judge's last look was image 1, which was open before: so nothing was made, which
    # is right for a file that doesn't exist. A right judge fails the request.
    result, _ = await run("missing_file", agent_server, tmp_path, [FAILED])

    assert result.checks_passed and not result.judge_passed and result.judge_was == "right"
    assert result.final_picture is None
    assert not any(r["cmd"] == "export_image" for r in bridge.requests)


async def test_the_photo_setup_opens_the_source_and_names_its_image(
    agent_server: MCPToolset, bridge: MockBridge, tmp_path: Path
):
    result, _ = await run("crop", agent_server, tmp_path, [FAILED])

    source = tmp_path / SOURCE_FILE
    assert source.exists()  # the input sits next to the outputs
    assert result.source_picture == SOURCE_FILE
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

    lines: list[str] = []
    async with agent_server_with(refuse_export) as server:
        run_settings = eval_run(server, tmp_path, FakeModel([{}, FAILED]), 1, lines)
        first, second = await evaluate(pick_cases(["circle", "missing_file"]), run_settings)

    assert first.stopped is not None and "file exists" in first.stopped
    assert first.checks == [CheckOutcome("the case ran to the end", False, first.stopped)]
    assert (second.name, second.position) == ("missing_file", 2)  # the next case still ran
