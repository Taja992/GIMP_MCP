"""The review loop: a fake model against our real server (child process) and the mock bridge."""

from pathlib import Path

import pytest
from fake_models import CUT_OFF, FakeModel, fake_verdict
from helpers import AgentServerWith, read_events
from mock_bridge import (
    FIRST_NEW_IMAGE,
    IMAGE_STATE_RESULT,
    JsonDict,
    MockBridge,
    canvas_session,
    error_reply,
    image_state_after,
    replying_to,
    standard_reply,
)
from pydantic_ai.mcp import MCPToolset

from gimp_agent.draw import DrawAttempt
from gimp_agent.judge import Verdict
from gimp_agent.loop import (
    NO_PICTURE,
    LayerRemovedError,
    Round,
    image_to_judge,
    report_verdict,
    run_loop,
    summary,
)
from gimp_agent.run_record import Tokens
from gimp_mcp.activity import SCHEMA_VERSION

pytestmark = pytest.mark.anyio

REQUEST = "a red circle in the middle"
OFF_CENTER = {"layout": "the circle is in the bottom-right corner"}
MOCK_IMAGE = 1  # the mock's open image; tests not about choosing an image say it's the target


async def test_a_round_keeps_its_picture_and_both_token_counts(agent_server: MCPToolset):
    # The eval saves these: what the judge saw, and what drawing and judging cost.
    rounds = await run_loop(
        REQUEST,
        server=agent_server,
        model=FakeModel([{}]).model,
        max_rounds=1,
        report=print,
        target_image=MOCK_IMAGE,
    )

    [done] = rounds
    assert done.picture is not None and done.picture.startswith(b"\x89PNG")
    assert done.draw_tokens is not None and done.draw_tokens.total > 0
    assert done.judge_tokens is not None and done.judge_tokens.total > 0
    assert done.tool_calls == ()  # the fake drawer only says it drew


async def test_all_pass_in_round_one_stops(agent_server: MCPToolset):
    fake = FakeModel([{}])
    rounds = await run_loop(
        REQUEST,
        server=agent_server,
        model=fake.model,
        max_rounds=3,
        report=lambda line: None,
        target_image=MOCK_IMAGE,
    )

    assert len(rounds) == 1
    assert rounds[0].failed == {}
    assert summary(rounds, 3) == "Done: every check passed in round 1 of 3."


async def test_fails_go_back_to_the_drawer_until_they_pass(agent_server: MCPToolset):
    fake = FakeModel([OFF_CENTER, {}])
    rounds = await run_loop(
        REQUEST,
        server=agent_server,
        model=fake.model,
        max_rounds=3,
        report=lambda line: None,
        target_image=MOCK_IMAGE,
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
        target_image=MOCK_IMAGE,
        judge_model=judge.model,
    )

    assert [r.failed for r in rounds] == [OFF_CENTER, {}]
    assert len(drawer.draw_prompts) == 2  # the drawer drew both rounds
    assert judge.draw_prompts == []  # the judge never drew
    assert judge.verdicts == []  # and gave both verdicts


async def test_stops_at_the_round_limit_and_says_what_still_fails(agent_server: MCPToolset):
    fake = FakeModel([OFF_CENTER, OFF_CENTER])
    rounds = await run_loop(
        REQUEST,
        server=agent_server,
        model=fake.model,
        max_rounds=2,
        report=lambda line: None,
        target_image=MOCK_IMAGE,
    )

    assert len(rounds) == 2
    assert summary(rounds, 2) == (
        "Stopped after 2 rounds. Still failing: layout (the circle is in the bottom-right corner)"
    )


async def test_rounds_are_written_to_the_activity_log(agent_server: MCPToolset, activity_log: Path):
    fake = FakeModel([OFF_CENTER, {}])
    await run_loop(
        REQUEST,
        server=agent_server,
        model=fake.model,
        max_rounds=3,
        report=lambda line: None,
        target_image=MOCK_IMAGE,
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
    # The log reads in the order things happened: a phase line when drawing and judging
    # start, the preview, then the round. (The loop's own get_image_state calls for the
    # layer checks and the server's tools_listed lines are left out here.)
    shown = [e for e in events if e["event"] != "tools_listed"]
    order = [e.get("tool") or e.get("phase") or "round" for e in shown]
    order = [step for step in order if step != "get_image_state"]
    assert order == ["drawing", "get_preview", "judging", "round"] * 2


async def test_no_picture_counts_as_a_failed_brief(agent_server_with: AgentServerWith):
    async def no_image(request: JsonDict) -> bytes:
        return error_reply(request, {"type": "NoImageError", "message": "no image is open"})

    async with agent_server_with(replying_to("export_preview", no_image)) as server:
        fake = FakeModel([])  # the judge is never asked: nothing to look at
        rounds = await run_loop(
            REQUEST,
            server=server,
            model=fake.model,
            max_rounds=2,
            report=print,
            target_image=MOCK_IMAGE,
        )

    assert [r.verdict for r in rounds] == [None, None]
    assert rounds[-1].failed == {"brief": NO_PICTURE}
    assert NO_PICTURE in fake.draw_prompts[1]  # round 2 is told nothing was drawn


async def test_a_round_without_a_picture_logs_no_image(
    agent_server_with: AgentServerWith, activity_log: Path
):
    # The round-2 log line once named round 1's image as "the image the judge looked at".
    exports = 0

    async def picture_once(request: JsonDict) -> bytes | None:
        nonlocal exports
        exports += 1
        if exports == 1:
            return await standard_reply(request)
        return error_reply(request, {"type": "NoImageError", "message": "no image is open"})

    async with agent_server_with(replying_to("export_preview", picture_once)) as server:
        fake = FakeModel([OFF_CENTER])
        rounds = await run_loop(
            REQUEST,
            server=server,
            model=fake.model,
            max_rounds=2,
            report=lambda line: None,
            target_image=MOCK_IMAGE,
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
        REQUEST,
        server=agent_server,
        model=fake.model,
        max_rounds=3,
        report=print,
        target_image=MOCK_IMAGE,
    )

    assert len(rounds) == 2 and rounds[0].verdict is None
    assert "cut off" in rounds[0].failed["brief"]
    assert "cut off" in fake.draw_prompts[1]  # round 2 is told why
    assert not rounds[1].failed


def test_the_judged_image_is_always_the_runs_own():
    assert image_to_judge(target=3, fixing=7, made={8}) == 3  # what the request is about
    assert image_to_judge(target=None, fixing=7, made={8, 9}) == 7  # the one being fixed
    assert image_to_judge(target=None, fixing=None, made={8, 9}) == 9  # the newest it made
    assert image_to_judge(target=None, fixing=None, made=set()) is None  # nothing of its own


async def test_an_image_from_before_the_run_is_never_judged(
    agent_server: MCPToolset, bridge: MockBridge
):
    # The first real eval judged the previous case's image and told the drawer to edit it.
    fake = FakeModel([])  # the judge is never asked: the run made nothing
    rounds = await run_loop(
        REQUEST, server=agent_server, model=fake.model, max_rounds=2, report=print
    )

    assert [r.failed for r in rounds] == [{"brief": NO_PICTURE}] * 2
    assert not any(r["cmd"] == "export_preview" for r in bridge.requests)
    assert "image_id=" not in fake.draw_prompts[1]  # round 2 isn't sent to image 1


async def test_the_image_the_run_made_is_judged_and_fixed(agent_server_with: AgentServerWith):
    fake = FakeModel([OFF_CENTER, {}], makes_canvas=True)  # a new canvas every round
    async with agent_server_with(canvas_session()) as server:
        rounds = await run_loop(
            REQUEST, server=server, model=fake.model, max_rounds=2, report=print
        )

    # Round 2 made another canvas, but the image being fixed is still the first one.
    assert [r.image_id for r in rounds] == [FIRST_NEW_IMAGE, FIRST_NEW_IMAGE]
    assert f"image_id={FIRST_NEW_IMAGE}" in fake.draw_prompts[1]


# The loop lists the layers at the start (2 get_image_state calls on the mock: the newest
# image, then image 1 by id), so later replies are what GIMP shows after drawing.
LAYERS_AT_START = 2
MOUTH = {"id": 9, "name": "mouth"}


async def run_with_layers_after_drawing(
    agent_server_with: AgentServerWith, layers: list[JsonDict], fake: FakeModel, max_rounds: int
) -> list[Round]:
    reply = replying_to("get_image_state", image_state_after(LAYERS_AT_START, layers))
    async with agent_server_with(reply) as server:
        return await run_loop(
            REQUEST,
            server=server,
            model=fake.model,
            max_rounds=max_rounds,
            report=print,
            target_image=MOCK_IMAGE,
        )


async def test_round_two_lists_the_layers_the_drawer_made(agent_server_with: AgentServerWith):
    fake = FakeModel([OFF_CENTER, {}])
    layers = [MOUTH, *IMAGE_STATE_RESULT["layers"]]  # everything from before, plus a mouth
    await run_with_layers_after_drawing(agent_server_with, layers, fake, max_rounds=2)

    assert 'Layers you made: 9 "mouth".' in fake.draw_prompts[1]
    assert "Background" not in fake.draw_prompts[1]  # the user's layers aren't offered


async def test_a_missing_layer_from_before_the_run_stops_the_loop(
    agent_server_with: AgentServerWith,
):
    fake = FakeModel([{}])
    layers = [MOUTH]  # the logo group and the background are gone
    with pytest.raises(LayerRemovedError, match=r"layer\(s\) 2, 3, 4 .* Ctrl\+Z"):
        await run_with_layers_after_drawing(agent_server_with, layers, fake, max_rounds=2)

    assert fake.verdicts == [{}]  # stopped before judging: nothing else happened


async def test_layers_are_protected_from_the_first_draw(
    agent_server: MCPToolset, monkeypatch: pytest.MonkeyPatch
):
    # run_loop lists the layers before round 1, so even round 1 can't remove one.
    seen: list[frozenset[int]] = []

    async def spy(*args: object, protected: frozenset[int], **kwargs: object) -> DrawAttempt:
        seen.append(protected)
        return DrawAttempt("Drew.", tool_calls=(), tokens=Tokens(0, 0))

    monkeypatch.setattr("gimp_agent.loop.draw", spy)
    await run_loop(
        REQUEST,
        server=agent_server,
        model=FakeModel([{}]).model,
        max_rounds=1,
        report=print,
        target_image=MOCK_IMAGE,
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
