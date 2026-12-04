"""The review loop: a fake model against our real server (child process) and the mock bridge.

One fake plays both parts: it answers as the judge when it gets the judge's
instructions, and as the drawing model otherwise.
"""

import json
from pathlib import Path

import pytest
from fake_models import fake_verdict
from helpers import point_server_at, read_events
from mock_bridge import (
    IMAGE_STATE_RESULT,
    JsonDict,
    MockBridge,
    error_reply,
    image_state_after,
    replying_to,
    standard_reply,
)
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, TextPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from gimp_agent.gimp_client import gimp_server
from gimp_agent.judge import JUDGE_INSTRUCTIONS, Verdict
from gimp_agent.loop import (
    NO_PICTURE,
    LayerRemovedError,
    Round,
    report_verdict,
    run_loop,
    summary,
)
from gimp_mcp.activity import SCHEMA_VERSION

pytestmark = pytest.mark.anyio

REQUEST = "a red circle in the middle"
OFF_CENTER = {"layout": "the circle is in the bottom-right corner"}
CUT_OFF = None  # FakeModel: the judge's answer is cut off this round


class FakeModel:
    """Draws by just saying so; judges with the next verdict from a list.

    A verdict of CUT_OFF makes the judge's answer run past its token cap.
    """

    def __init__(self, verdicts: list[dict[str, str] | None]) -> None:
        self.verdicts = list(verdicts)
        self.draw_prompts: list[str] = []
        self.model = FunctionModel(self.respond)

    def respond(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if info.instructions == JUDGE_INSTRUCTIONS.strip():
            verdict = self.verdicts.pop(0)
            if verdict is CUT_OFF:
                return ModelResponse(parts=[], finish_reason="length")
            return ModelResponse(parts=[TextPart(json.dumps(fake_verdict(verdict)))])
        first = messages[0]
        assert isinstance(first, ModelRequest)
        prompt = next(part for part in first.parts if isinstance(part, UserPromptPart))
        assert isinstance(prompt.content, str)
        self.draw_prompts.append(prompt.content)
        return ModelResponse(parts=[TextPart("Drew a red circle.")])


async def test_all_pass_in_round_one_stops(agent_server: MCPToolset):
    fake = FakeModel([{}])
    rounds = await run_loop(
        REQUEST, server=agent_server, model=fake.model, max_rounds=3, report=lambda line: None
    )

    assert len(rounds) == 1
    assert rounds[0].failed == {}
    assert summary(rounds, 3) == "Done: every check passed in round 1 of 3."


async def test_fails_go_back_to_the_drawer_until_they_pass(agent_server: MCPToolset):
    fake = FakeModel([OFF_CENTER, {}])
    rounds = await run_loop(
        REQUEST, server=agent_server, model=fake.model, max_rounds=3, report=lambda line: None
    )

    assert [r.failed for r in rounds] == [OFF_CENTER, {}]
    assert "Fix only these" not in fake.draw_prompts[0]  # round 1: just the request
    assert "- layout: the circle is in the bottom-right corner" in fake.draw_prompts[1]
    # Round 2 is told which image to fix: the one the judge looked at (the mock's image 1).
    assert [r.image_id for r in rounds] == [1, 1]
    assert "give image_id=1 to draw_shape" in fake.draw_prompts[1]
    assert "Layers you made" not in fake.draw_prompts[1]  # the mock's layers were all there


async def test_separate_judge_model_judges_and_drawer_only_draws(agent_server: MCPToolset):
    drawer = FakeModel([])  # no verdicts: being asked to judge would fail (pop from empty)
    judge = FakeModel([OFF_CENTER, {}])
    rounds = await run_loop(
        REQUEST,
        server=agent_server,
        model=drawer.model,
        max_rounds=3,
        report=lambda line: None,
        judge_model=judge.model,
    )

    assert [r.failed for r in rounds] == [OFF_CENTER, {}]
    assert len(drawer.draw_prompts) == 2  # the drawer drew both rounds
    assert judge.draw_prompts == []  # the judge never drew
    assert judge.verdicts == []  # and gave both verdicts


async def test_stops_at_the_round_limit_and_says_what_still_fails(agent_server: MCPToolset):
    fake = FakeModel([OFF_CENTER, OFF_CENTER])
    rounds = await run_loop(
        REQUEST, server=agent_server, model=fake.model, max_rounds=2, report=lambda line: None
    )

    assert len(rounds) == 2
    assert summary(rounds, 2) == (
        "Stopped after 2 rounds. Still failing: layout (the circle is in the bottom-right corner)"
    )


async def test_rounds_are_written_to_the_activity_log(agent_server: MCPToolset, activity_log: Path):
    fake = FakeModel([OFF_CENTER, {}])
    await run_loop(
        REQUEST, server=agent_server, model=fake.model, max_rounds=3, report=lambda line: None
    )

    events = read_events(activity_log)
    rounds = [event for event in events if event["event"] == "agent_round"]
    assert [(e["round"], e["passed"], e["failed"]) for e in rounds] == [
        (1, False, OFF_CENTER),
        (2, True, {}),
    ]
    assert rounds[0]["request"] == REQUEST
    assert rounds[0]["differences"] == []  # the judge's list (fake_verdict lists none)
    assert rounds[0]["schema"] == SCHEMA_VERSION  # same envelope as the server's lines
    assert {"time", "pid"} <= rounds[0].keys()
    # Each round comes after its preview call, so the log reads in the order things happened.
    # (The loop's own get_image_state calls for the layer checks are left out here.)
    order = [e.get("tool") or "round" for e in events if e.get("tool") != "get_image_state"]
    assert order == ["get_preview", "round", "get_preview", "round"]


async def test_no_picture_counts_as_a_failed_brief(monkeypatch: pytest.MonkeyPatch):
    async def no_image(request: JsonDict) -> bytes:
        return error_reply(request, {"type": "NoImageError", "message": "no image is open"})

    async with MockBridge(replying_to("export_preview", no_image)) as plugin:
        point_server_at(monkeypatch, plugin.port)
        async with gimp_server() as server:
            fake = FakeModel([])  # the judge is never asked: nothing to look at
            rounds = await run_loop(
                REQUEST, server=server, model=fake.model, max_rounds=2, report=print
            )

    assert [r.verdict for r in rounds] == [None, None]
    assert rounds[-1].failed == {"brief": NO_PICTURE}
    assert NO_PICTURE in fake.draw_prompts[1]  # round 2 is told nothing was drawn


async def test_a_round_without_a_picture_logs_no_image(
    monkeypatch: pytest.MonkeyPatch, activity_log: Path
):
    # The round-2 log line once named round 1's image as "the image the judge looked at".
    exports = 0

    async def picture_once(request: JsonDict) -> bytes | None:
        nonlocal exports
        exports += 1
        if exports == 1:
            return await standard_reply(request)
        return error_reply(request, {"type": "NoImageError", "message": "no image is open"})

    async with MockBridge(replying_to("export_preview", picture_once)) as plugin:
        point_server_at(monkeypatch, plugin.port)
        async with gimp_server() as server:
            fake = FakeModel([OFF_CENTER])
            rounds = await run_loop(
                REQUEST, server=server, model=fake.model, max_rounds=2, report=lambda line: None
            )

    assert [r.image_id for r in rounds] == [1, None]
    logged = [e for e in read_events(activity_log) if e["event"] == "agent_round"]
    assert [e["image_id"] for e in logged] == [1, None]
    assert logged[1]["differences"] is None  # nothing was judged
    assert "image_id=1" in fake.draw_prompts[1]  # round 2 still fixes round 1's image


async def test_a_cut_off_verdict_fails_the_round_and_the_run_goes_on(
    agent_server: MCPToolset,
):
    fake = FakeModel([CUT_OFF, {}])  # round 1: runaway judge answer; round 2: all pass

    rounds = await run_loop(
        REQUEST, server=agent_server, model=fake.model, max_rounds=3, report=print
    )

    assert len(rounds) == 2 and rounds[0].verdict is None
    assert "cut off" in rounds[0].failed["brief"]
    assert "cut off" in fake.draw_prompts[1]  # round 2 is told why
    assert not rounds[1].failed


# The loop lists the layers at the start (2 get_image_state calls on the mock: the newest
# image, then image 1 by id), so later replies are what GIMP shows after drawing.
LAYERS_AT_START = 2
MOUTH = {"id": 9, "name": "mouth"}


async def run_with_layers_after_drawing(
    monkeypatch: pytest.MonkeyPatch, layers: list[JsonDict], fake: FakeModel, max_rounds: int
) -> list[Round]:
    async with MockBridge(
        replying_to("get_image_state", image_state_after(LAYERS_AT_START, layers))
    ) as plugin:
        point_server_at(monkeypatch, plugin.port)
        async with gimp_server() as server:
            return await run_loop(
                REQUEST, server=server, model=fake.model, max_rounds=max_rounds, report=print
            )


async def test_round_two_lists_the_layers_the_drawer_made(monkeypatch: pytest.MonkeyPatch):
    fake = FakeModel([OFF_CENTER, {}])
    layers = [MOUTH, *IMAGE_STATE_RESULT["layers"]]  # everything from before, plus a mouth
    await run_with_layers_after_drawing(monkeypatch, layers, fake, max_rounds=2)

    assert 'Layers you made: 9 "mouth".' in fake.draw_prompts[1]
    assert "Background" not in fake.draw_prompts[1]  # the user's layers aren't offered


async def test_a_missing_layer_from_before_the_run_stops_the_loop(monkeypatch: pytest.MonkeyPatch):
    fake = FakeModel([{}])
    layers = [MOUTH]  # the logo group and the background are gone
    with pytest.raises(LayerRemovedError, match=r"layer\(s\) 2, 3, 4 .* Ctrl\+Z"):
        await run_with_layers_after_drawing(monkeypatch, layers, fake, max_rounds=2)

    assert fake.verdicts == [{}]  # stopped before judging: nothing else happened


async def test_layers_are_protected_from_the_first_draw(
    agent_server: MCPToolset, monkeypatch: pytest.MonkeyPatch
):
    # run_loop lists the layers before round 1, so even round 1 can't remove one.
    seen: list[frozenset[int]] = []

    async def spy(*args: object, protected: frozenset[int], **kwargs: object) -> str:
        seen.append(protected)
        return "Drew."

    monkeypatch.setattr("gimp_agent.loop.draw", spy)
    await run_loop(
        REQUEST, server=agent_server, model=FakeModel([{}]).model, max_rounds=1, report=print
    )

    assert seen == [frozenset({2, 3, 4})]  # the mock image's layers, groups' children too


def test_progress_lines(capsys: pytest.CaptureFixture[str]):
    # report_verdict prints one line per check; checked through the real printing path.
    result = Verdict.model_validate(fake_verdict(OFF_CENTER))
    report_verdict(Round(1, "Drew it.", result, 2.0), print)
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "  sees: a red circle"  # the judge's description comes first
    assert "  FAIL  layout: the circle is in the bottom-right corner" in lines
    assert "  PASS  colors: looks right" in lines
    assert lines[-1] == "  (2 s)"
