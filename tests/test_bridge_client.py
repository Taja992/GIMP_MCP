import asyncio
import json

import pytest
from mock_bridge import PING_RESULT, JsonDict, MockBridge, free_port

from gimp_mcp.bridge_client import (
    BridgeClient,
    BridgeNotConnectedError,
    BridgeReplyError,
    BridgeTimeoutError,
)
from gimp_mcp.config import DEFAULT_TIMEOUT

pytestmark = pytest.mark.anyio  # run every async test in this file with anyio


async def test_ping_returns_the_bridge_reply(bridge: MockBridge, client: BridgeClient):
    reply = await client.send("ping")

    assert reply["ok"] is True
    assert reply["result"] == PING_RESULT
    assert bridge.requests == [{"id": reply["id"], "cmd": "ping", "args": {}}]


async def test_error_reply_is_returned_not_raised(client: BridgeClient):
    reply = await client.send("no_such_command")

    assert reply["ok"] is False
    assert reply["error"]["type"] == "UnknownCommand"


async def test_no_bridge_raises_not_connected_with_hint():
    client = BridgeClient(port=free_port(), timeout=DEFAULT_TIMEOUT)

    with pytest.raises(BridgeNotConnectedError) as caught:
        await client.send("ping")

    assert "not connected" in caught.value.message
    assert "Start Bridge" in caught.value.hint


async def test_slow_reply_raises_timeout():
    async def slow_reply(request: JsonDict) -> bytes | None:
        await asyncio.sleep(0.5)
        return None

    async with MockBridge(slow_reply) as bridge:
        with pytest.raises(BridgeTimeoutError):
            await BridgeClient(port=bridge.port, timeout=0.05).send("ping")


async def test_a_call_can_wait_longer_than_the_client_timeout():
    async def slowish_reply(request: JsonDict) -> bytes | None:
        await asyncio.sleep(0.1)
        return json.dumps({"id": request["id"], "ok": True, "result": {}}).encode()

    async with MockBridge(slowish_reply) as bridge:
        client = BridgeClient(port=bridge.port, timeout=0.05)
        reply = await client.send("ping", timeout=DEFAULT_TIMEOUT)  # e.g. execute_python's own

    assert reply["ok"] is True


async def test_hang_up_without_reply_raises_reply_error():
    async def hang_up(request: JsonDict) -> bytes | None:
        return None

    async with MockBridge(hang_up) as bridge:
        with pytest.raises(BridgeReplyError):
            await BridgeClient(port=bridge.port, timeout=DEFAULT_TIMEOUT).send("ping")


async def test_reply_for_another_request_raises_reply_error():
    async def wrong_id(request: JsonDict) -> bytes | None:
        return b'{"id": "someone-else", "ok": true, "result": {}}'

    async with MockBridge(wrong_id) as bridge:
        with pytest.raises(BridgeReplyError):
            await BridgeClient(port=bridge.port, timeout=DEFAULT_TIMEOUT).send("ping")


async def test_client_recovers_when_bridge_restarts(bridge: MockBridge, client: BridgeClient):
    assert (await client.send("ping"))["ok"] is True

    port = bridge.port
    await bridge.stop()  # GIMP quits
    with pytest.raises(BridgeNotConnectedError):
        await client.send("ping")

    await bridge.start(port)  # GIMP is back, same port
    assert (await client.send("ping"))["ok"] is True
