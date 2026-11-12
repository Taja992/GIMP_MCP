import asyncio
import socket

import pytest
from mock_bridge import JsonDict, MockBridge

from gimp_mcp.bridge_client import (
    BridgeClient,
    BridgeNotConnectedError,
    BridgeReplyError,
    BridgeTimeoutError,
)


def free_port() -> int:
    """Find a port that nothing is listening on."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def test_ping_returns_the_bridge_reply(bridge: MockBridge, client: BridgeClient):
    reply = await client.send("ping")

    assert reply["ok"] is True
    assert reply["result"] == {"pong": True}
    assert bridge.requests == [{"id": reply["id"], "cmd": "ping", "args": {}}]


async def test_error_reply_is_returned_not_raised(client: BridgeClient):
    reply = await client.send("no_such_command")

    assert reply["ok"] is False
    assert reply["error"]["type"] == "UnknownCommand"


async def test_no_bridge_raises_not_connected_with_hint():
    client = BridgeClient(port=free_port())

    with pytest.raises(BridgeNotConnectedError) as caught:
        await client.send("ping")

    assert "not connected" in caught.value.message
    assert "Start Bridge" in caught.value.hint


async def test_slow_reply_raises_timeout():
    async def slow_reply(request: JsonDict) -> bytes | None:
        await asyncio.sleep(0.5)
        return None

    bridge = MockBridge(slow_reply)
    await bridge.start()
    try:
        with pytest.raises(BridgeTimeoutError):
            await BridgeClient(port=bridge.port).send("ping", timeout=0.05)
    finally:
        await bridge.stop()


async def test_hang_up_without_reply_raises_reply_error():
    async def hang_up(request: JsonDict) -> bytes | None:
        return None

    bridge = MockBridge(hang_up)
    await bridge.start()
    try:
        with pytest.raises(BridgeReplyError):
            await BridgeClient(port=bridge.port).send("ping")
    finally:
        await bridge.stop()


async def test_reply_for_another_request_raises_reply_error():
    async def wrong_id(request: JsonDict) -> bytes | None:
        return b'{"id": "someone-else", "ok": true, "result": {}}'

    bridge = MockBridge(wrong_id)
    await bridge.start()
    try:
        with pytest.raises(BridgeReplyError):
            await BridgeClient(port=bridge.port).send("ping")
    finally:
        await bridge.stop()


async def test_client_recovers_when_bridge_restarts(bridge: MockBridge, client: BridgeClient):
    assert (await client.send("ping"))["ok"] is True

    port = bridge.port
    await bridge.stop()  # GIMP quits
    with pytest.raises(BridgeNotConnectedError):
        await client.send("ping")

    await bridge.start(port)  # GIMP is back, same port
    assert (await client.send("ping"))["ok"] is True
