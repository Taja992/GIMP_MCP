"""The review loop: a fake model against our real server (child process) and the mock bridge.

One fake plays both parts: it answers as the judge when it gets the judge's
instructions, and as the drawing model otherwise.
"""

import json
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest
from mock_bridge import JsonDict, MockBridge, standard_reply
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, TextPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from gimp_agent.draw import gimp_server
from gimp_agent.judge import JUDGE_INSTRUCTIONS, Verdict
from gimp_agent.loop import (
    NO_PICTURE,
    Round,
    open_image_ids,
    report_verdict,
    run_loop,
    show_result,
    summary,
)
from gimp_mcp.activity import SCHEMA_VERSION
from gimp_mcp.guidance import CHECKS

pytestmark = pytest.mark.anyio

REQUEST = "a red circle in the middle"
OFF_CENTER = {"layout": "the circle is in the bottom-right corner"}


def verdict(failed: dict[str, str]) -> str:
    """A judge answer as JSON: everything passes except `failed`."""
    checks = {
        name: {"reason": failed.get(name, "looks right"), "passed": name not in failed}
        for name, _ in CHECKS
    }
    return json.dumps({"description": "a red circle", "differences": [], **checks})


class FakeModel:
    """Draws by just saying so; judges with the next verdict from a list."""

    def __init__(self, verdicts: list[dict[str, str]]) -> None:
        self.verdicts = list(verdicts)
        self.draw_prompts: list[str] = []
        self.model = FunctionModel(self.respond)

    def respond(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if info.instructions == JUDGE_INSTRUCTIONS.strip():
            return ModelResponse(parts=[TextPart(verdict(self.verdicts.pop(0)))])
        first = messages[0]
        assert isinstance(first, ModelRequest)
        prompt = next(part for part in first.parts if isinstance(part, UserPromptPart))
        assert isinstance(prompt.content, str)
        self.draw_prompts.append(prompt.content)
        return ModelResponse(parts=[TextPart("Drew a red circle.")])


async def open_server(reply: Callable, monkeypatch: pytest.MonkeyPatch):
    plugin = MockBridge(reply)
    await plugin.start()
    monkeypatch.setenv("GIMP_MCP_PORT", str(plugin.port))
    return plugin


@pytest.fixture
async def server(bridge: MockBridge, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[MCPToolset]:
    """Our real server as a child process, talking to the standard mock bridge."""
    monkeypatch.setenv("GIMP_MCP_PORT", str(bridge.port))
    async with gimp_server() as toolset:
        yield toolset


async def test_all_pass_in_round_one_stops(server: MCPToolset):
    fake = FakeModel([{}])
    rounds = await run_loop(REQUEST, server, fake.model, max_rounds=3, report=lambda line: None)

    assert len(rounds) == 1
    assert rounds[0].failed == {}
    assert summary(rounds, 3) == "Done: every check passed in round 1 of 3."


async def test_fails_go_back_to_the_drawer_until_they_pass(server: MCPToolset):
    fake = FakeModel([OFF_CENTER, {}])
    rounds = await run_loop(REQUEST, server, fake.model, max_rounds=3, report=lambda line: None)

    assert [r.failed for r in rounds] == [OFF_CENTER, {}]
    assert "Fix only these" not in fake.draw_prompts[0]  # round 1: just the request
    assert "- layout: the circle is in the bottom-right corner" in fake.draw_prompts[1]
    # Round 2 is told which image to fix: the one the judge looked at (the mock's image 1).
    assert [r.image_id for r in rounds] == [1, 1]
    assert "image = Gimp.Image.get_by_id(1)" in fake.draw_prompts[1]


async def test_final_image_made_by_this_run_gets_a_window(server: MCPToolset, bridge: MockBridge):
    assert await open_image_ids(server) == {1}  # what the mock's get_image_state lists
    await show_result(server, image_id=5, before={1})

    [code] = [r["args"]["code"] for r in bridge.requests if r["cmd"] == "execute_python"]
    assert "Gimp.Image.get_by_id(5)" in code
    assert "Gimp.Display.new(image)" in code
    assert "image.is_valid()" in code  # get_by_id trap: closed ids still give an object


async def test_images_open_before_the_run_get_no_second_window(
    server: MCPToolset, bridge: MockBridge
):
    assert await show_result(server, image_id=1, before={1}) is False
    assert await show_result(server, image_id=None, before=set()) is False  # nothing drawn
    assert not [r for r in bridge.requests if r["cmd"] == "execute_python"]


async def test_separate_judge_model_judges_and_drawer_only_draws(server: MCPToolset):
    drawer = FakeModel([])  # no verdicts: being asked to judge would fail (pop from empty)
    judge = FakeModel([OFF_CENTER, {}])
    rounds = await run_loop(
        REQUEST,
        server,
        drawer.model,
        max_rounds=3,
        report=lambda line: None,
        judge_model=judge.model,
    )

    assert [r.failed for r in rounds] == [OFF_CENTER, {}]
    assert len(drawer.draw_prompts) == 2  # the drawer drew both rounds
    assert judge.draw_prompts == []  # the judge never drew
    assert judge.verdicts == []  # and gave both verdicts


async def test_stops_at_the_round_limit_and_says_what_still_fails(server: MCPToolset):
    fake = FakeModel([OFF_CENTER, OFF_CENTER])
    rounds = await run_loop(REQUEST, server, fake.model, max_rounds=2, report=lambda line: None)

    assert len(rounds) == 2
    assert summary(rounds, 2) == (
        "Stopped after 2 rounds. Still failing: layout (the circle is in the bottom-right corner)"
    )


async def test_rounds_are_written_to_the_activity_log(server: MCPToolset, activity_log: Path):
    fake = FakeModel([OFF_CENTER, {}])
    await run_loop(REQUEST, server, fake.model, max_rounds=3, report=lambda line: None)

    events = [json.loads(line) for line in activity_log.read_text(encoding="utf-8").splitlines()]
    rounds = [event for event in events if event["event"] == "agent_round"]
    assert [(e["round"], e["passed"], e["failed"]) for e in rounds] == [
        (1, False, OFF_CENTER),
        (2, True, {}),
    ]
    assert rounds[0]["request"] == REQUEST
    assert rounds[0]["schema"] == SCHEMA_VERSION  # same envelope as the server's lines
    assert {"time", "pid"} <= rounds[0].keys()
    # Each round comes after its preview call, so the log reads in the order things happened.
    order = [e.get("tool") or "round" for e in events]
    assert order == ["get_preview", "round", "get_preview", "round"]


async def test_no_picture_counts_as_a_failed_brief(monkeypatch: pytest.MonkeyPatch):
    async def no_image(request: JsonDict) -> bytes | None:
        if request["cmd"] == "export_preview":
            error = {"type": "NoImageError", "message": "no image is open"}
            return json.dumps({"id": request["id"], "ok": False, "error": error}).encode()
        return await standard_reply(request)

    plugin = await open_server(no_image, monkeypatch)
    try:
        async with gimp_server() as server:
            fake = FakeModel([])  # the judge is never asked: nothing to look at
            rounds = await run_loop(REQUEST, server, fake.model, max_rounds=2, report=print)
    finally:
        await plugin.stop()

    assert [r.verdict for r in rounds] == [None, None]
    assert rounds[-1].failed == {"brief": NO_PICTURE}
    assert NO_PICTURE in fake.draw_prompts[1]  # round 2 is told nothing was drawn


def test_progress_lines(capsys: pytest.CaptureFixture[str]):
    # report_verdict prints one line per check; checked through the real printing path.
    result = Verdict.model_validate_json(verdict(OFF_CENTER))
    report_verdict(Round(1, "Drew it.", result, 2.0), print)
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "  sees: a red circle"  # the judge's description comes first
    assert "  FAIL  layout: the circle is in the bottom-right corner" in lines
    assert "  PASS  colors: looks right" in lines
    assert lines[-1] == "  (2 s)"
