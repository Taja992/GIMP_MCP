import json
from pathlib import Path

import pytest
from helpers import ToolCaller, point_server_at, read_events
from mcp import Client
from mock_bridge import free_port

from gimp_mcp.activity import MAX_TEXT_LENGTH, SCHEMA_VERSION, Outcome, outcome
from gimp_mcp.config import ACTIVITY_LOG_SETTING, ALLOW_PYTHON_SETTING
from gimp_mcp.server import server

pytestmark = pytest.mark.anyio

# Each call_tool runs a fresh server, which writes the log and closes it when done.


async def test_successful_call_is_logged(call_tool: ToolCaller, activity_log: Path):
    await call_tool("ping_gimp", {})

    [event] = read_events(activity_log)  # exactly one line: listing tools etc. isn't logged
    assert event["schema"] == SCHEMA_VERSION
    assert event["event"] == "tool_call"
    assert event["tool"] == "ping_gimp"
    assert event["args"] == {}
    assert event["ok"] is True
    assert event["error_type"] is None
    assert event["error_message"] is None
    assert event["picture"] is False
    assert isinstance(event["duration_ms"], int)
    assert "time" in event
    assert "pid" in event


async def test_bridge_error_is_logged(monkeypatch: pytest.MonkeyPatch, activity_log: Path):
    point_server_at(monkeypatch, free_port())  # no GIMP listening
    async with Client(server, raise_exceptions=True) as client:
        await client.call_tool("ping_gimp", {})

    [event] = read_events(activity_log)
    assert event["ok"] is False
    assert event["error_type"] == "BridgeNotConnectedError"
    assert "GIMP" in event["error_message"]  # the message the model read, not just its type


async def test_refused_call_is_logged(
    call_tool: ToolCaller, monkeypatch: pytest.MonkeyPatch, activity_log: Path
):
    monkeypatch.setenv(ALLOW_PYTHON_SETTING, "0")
    await call_tool("execute_python", {"code": "print(1)"})

    [event] = read_events(activity_log)
    assert event["error_type"] == "PythonDisabled"  # never reached GIMP, still logged


async def test_bad_arguments_are_logged(call_tool: ToolCaller, activity_log: Path):
    await call_tool("execute_python", {"code": "x = 1", "timeout_seconds": 0})

    [event] = read_events(activity_log)
    assert event["ok"] is False
    assert event["error_type"] == "ToolError"  # the SDK rejected it before our code ran
    assert "timeout_seconds" in event["error_message"]


async def test_long_text_arguments_are_shortened(call_tool: ToolCaller, activity_log: Path):
    code = "x = 1\n" * 100  # 600 characters
    await call_tool("execute_python", {"code": code})

    [event] = read_events(activity_log)
    logged = event["args"]["code"]
    assert logged.startswith(code[:MAX_TEXT_LENGTH])
    assert logged.endswith(f"(+{len(code) - MAX_TEXT_LENGTH} chars)")


async def test_a_picture_reply_is_marked(call_tool: ToolCaller, activity_log: Path):
    await call_tool("get_preview", {})

    [event] = read_events(activity_log)
    assert event["ok"] is True
    assert event["picture"] is True


async def test_log_can_be_turned_off(
    call_tool: ToolCaller, monkeypatch: pytest.MonkeyPatch, activity_log: Path
):
    monkeypatch.setenv(ACTIVITY_LOG_SETTING, "off")
    await call_tool("ping_gimp", {})

    assert not activity_log.exists()


def test_outcome_reads_errors_from_text_content():
    # Tools that return images can't use structured content; their errors arrive as JSON text.
    error = {"ok": False, "error": {"type": "NoImage", "message": "...", "hint": "..."}}
    result = {"content": [{"type": "text", "text": json.dumps(error)}], "isError": False}

    assert outcome(result) == Outcome(ok=False, error_type="NoImage", error_message="...")


def test_outcome_treats_plain_text_and_images_as_ok():
    result = {"content": [{"type": "image", "data": "..."}, {"type": "text", "text": "hello"}]}

    assert outcome(result) == Outcome(ok=True, picture=True)


def test_long_error_messages_are_shortened():
    error = {"ok": False, "error": {"type": "Boom", "message": "x" * 500, "hint": "..."}}

    logged = outcome({"structuredContent": error}).error_message

    assert logged is not None
    assert logged.endswith(f"(+{500 - MAX_TEXT_LENGTH} chars)")
