"""The parts every tool shares (gimp_mcp/app.py). The lifespan and call_bridge are
exercised by every tool test; this file covers the small helpers and the working-image
guard (the server half; the bridge half is checked against real GIMP)."""

import pytest
from helpers import bridge_constant, bridge_dict_keys, point_server_at
from mcp import Client
from mock_bridge import (
    PREVIEW_SIZE,
    JsonDict,
    MockBridge,
    export_preview_result,
    ok_reply,
    replying_to,
    write_temp_png,
)

from gimp_mcp.app import (
    READS_ONLY_COMMANDS,
    WORKING_IMAGE_ARG,
    given_args,
    image_in,
    server,
    with_working_image,
)

pytestmark = pytest.mark.anyio


def test_given_args_drops_only_what_was_left_out():
    args = given_args(x=0, name=None, overwrite=False, points=[], text="")

    # 0, False, [] and "" are real values the model gave; only None means "left out".
    assert args == {"x": 0, "overwrite": False, "points": [], "text": ""}


# --- The working-image guard ---


def test_a_changing_command_with_a_layer_carries_the_working_image():
    for args in ({"layer_id": 48}, {"above_layer_id": 2, "name": "sky"}):
        assert with_working_image("adjust_colors", args, 5) == {**args, WORKING_IMAGE_ARG: 5}


@pytest.mark.parametrize(
    ("command", "args", "working"),
    [
        ("adjust_colors", {"layer_id": 48}, None),  # nothing worked on yet
        ("draw_shape", {"layer_id": 48, "image_id": 3}, 5),  # image_id given: explicit wins
        ("draw_shape", {"shape": "ellipse"}, 5),  # no layer named
        ("export_preview", {"layer_id": 48}, 5),  # only reads the layer
        ("save_palette", {"from_layer_id": 48}, 5),
        ("ping", None, 5),
    ],
)
def test_other_commands_are_sent_as_they_are(command: str, args: dict | None, working: int):
    assert with_working_image(command, args, working) == args


def test_the_image_a_reply_is_about():
    assert image_in({"ok": True, "result": {"image_id": 3, "name": "photo.png"}}) == 3
    assert image_in({"ok": True, "result": {"pong": True}}) is None
    assert image_in({"ok": True, "result": ["not", "a", "dict"]}) is None
    assert image_in({"ok": False, "error": {"type": "WrongImage"}}) is None


async def picture_of_image_3(request: JsonDict) -> bytes:
    """export_preview showing image 3, the one the canned open_image reply opened."""
    path = write_temp_png(PREVIEW_SIZE)
    return ok_reply(request, export_preview_result(path, PREVIEW_SIZE, image_id=3))


async def test_the_working_image_follows_the_replies(monkeypatch: pytest.MonkeyPatch):
    async with MockBridge(replying_to("export_preview", picture_of_image_3)) as bridge:
        point_server_at(monkeypatch, bridge.port)
        async with Client(server, raise_exceptions=True) as client:
            await client.call_tool("open_image", {"path": "C:/photo.png"})  # image 3
            await client.call_tool("adjust_colors", {"layer_id": 48, "desaturate": True})

    sent = {request["cmd"]: request["args"] for request in bridge.requests}
    assert sent["open_image"] == {"path": "C:/photo.png"}  # nothing worked on yet
    assert sent["adjust_colors"] == {"layer_id": 48, "desaturate": True, WORKING_IMAGE_ARG: 3}
    assert WORKING_IMAGE_ARG not in sent["export_preview"]  # names its image itself


def test_the_bridge_reads_the_same_argument_name():
    assert bridge_constant("WORKING_IMAGE_ARG") == WORKING_IMAGE_ARG


def test_reading_commands_are_real_bridge_commands():
    assert set(READS_ONLY_COMMANDS) <= set(bridge_dict_keys("HANDLERS"))
