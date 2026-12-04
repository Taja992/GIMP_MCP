"""A fake GIMP bridge for tests: a real TCP server that speaks the wire protocol.

Tests use real sockets, so the client code under test is exactly what runs
against GIMP. Only the replies are fake.
"""

import asyncio
import json
import socket
import tempfile
from collections.abc import Awaitable, Callable
from importlib.metadata import version
from pathlib import Path

from PIL import Image

from gimp_mcp.bridge_client import PROTOCOL_VERSION, JsonDict

# What an up-to-date plug-in answers to "ping".
PING_RESULT: JsonDict = {
    "pong": True,
    "bridge_version": version("gimp-mcp"),
    "protocol_version": PROTOCOL_VERSION,
}


def free_port() -> int:
    """Find a port that nothing is listening on (for "bridge not running" tests)."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# Given a request, return the raw reply line (without the newline),
# or None to hang up without replying.
ReplyFunction = Callable[[JsonDict], Awaitable[bytes | None]]


PREVIEW_SIZE = (400, 200)  # the image the standard export_preview reply "exports"


def write_temp_png(size: tuple[int, int], color: tuple[int, ...] = (255, 0, 0, 255)) -> Path:
    """Save a one-color RGBA PNG to a temp file, like the bridge's export_preview does."""
    with tempfile.NamedTemporaryFile(prefix="mock_preview_", suffix=".png", delete=False) as file:
        Image.new("RGBA", size, color).save(file, format="PNG")
    return Path(file.name)


def export_preview_result(path: Path, size: tuple[int, int], image_id: int = 1) -> JsonDict:
    """The result the real bridge returns for export_preview."""
    return {"image_id": image_id, "width": size[0], "height": size[1], "path": str(path)}


# What the real bridge returned for a test image (verified against GIMP 3.2.6):
# a hidden background and a group holding one layer.
IMAGE_STATE_RESULT: JsonDict = {
    "image_id": 1,
    "name": "[Untitled]",
    "file": None,
    "width": 300,
    "height": 200,
    "mode": "rgb",
    "unsaved_changes": True,
    "selection": {"x": 10, "y": 20, "width": 50, "height": 60},
    "foreground": "#ffa500",
    "background": "#1e66f5",
    "selected_layer_ids": [4],
    "layers": [
        {
            "id": 3,
            "name": "Logo group",
            "visible": True,
            "opacity": 100.0,
            "mode": "normal",
            "x": 40,
            "y": 30,
            "width": 100,
            "height": 80,
            "has_alpha": True,
            "children": [
                {
                    "id": 4,
                    "name": "Circle",
                    "visible": True,
                    "opacity": 75.0,
                    "mode": "multiply",
                    "x": 40,
                    "y": 30,
                    "width": 100,
                    "height": 80,
                    "has_alpha": True,
                }
            ],
        },
        {
            "id": 2,
            "name": "Background",
            "visible": False,
            "opacity": 100.0,
            "mode": "normal",
            "x": 0,
            "y": 0,
            "width": 300,
            "height": 200,
            "has_alpha": False,
        },
    ],
    "checkpoints": [{"name": "1", "time": "14:03:22", "bytes": 5820}],
    "open_images": [{"image_id": 1, "name": "[Untitled]", "width": 300, "height": 200}],
}


def create_canvas_result(args: JsonDict) -> JsonDict:
    """What the real bridge returns for create_canvas in a GIMP with a screen."""
    return {
        "image_id": 1,
        "layer_id": 2,
        "width": args["width"],
        "height": args["height"],
        "window": "opened",
    }


# What the real bridge returns for draw_shape (same fields as on GIMP 3.2.6): a 200 px ellipse.
DRAW_SHAPE_RESULT: JsonDict = {
    "image_id": 1,
    "layer_id": 5,
    "layer_name": "face",
    "shape": "ellipse",
    "box": {"x": 156, "y": 156, "width": 200, "height": 200},
    "vector": False,
}


# What the real bridge returns for these commands (same fields as on GIMP 3.2.6).
# CHANGED_LAYER: the reply for a command that made or changed one layer.
CHANGED_LAYER: JsonDict = {
    "image_id": 1,
    "layer_id": 9,
    "layer_name": "Hello",
    "x": 226,
    "y": 232,
    "width": 61,
    "height": 48,
}
# LAYER_DETAILS: CHANGED_LAYER plus what update_layer can change.
LAYER_DETAILS: JsonDict = {
    **CHANGED_LAYER,
    "opacity": 100.0,
    "visible": True,
    "mode": "normal",
    "position": 0,
}
CANNED_RESULTS: dict[str, JsonDict] = {
    "open_image": {
        "image_id": 3,
        "name": "photo.png",
        "width": 640,
        "height": 480,
        "layers": [{"layer_id": 7, "name": "photo.png"}],
        "window": "opened",
    },
    "export_image": {
        "image_id": 1,
        "path": "C:/out/logo.png",
        "bytes": 2048,
        "width": 512,
        "height": 512,
    },
    "select_region": {"image_id": 1, "selection": {"x": 10, "y": 20, "width": 30, "height": 40}},
    "select_by_color": {"image_id": 1, "selection": {"x": 0, "y": 0, "width": 512, "height": 512}},
    "transform_layer": CHANGED_LAYER,
    "resize_canvas": {"image_id": 1, "width": 612, "height": 612},
    "add_text": {
        **CHANGED_LAYER,
        "font": "Sans-serif",
        "box": {"x": 226, "y": 232, "width": 61, "height": 48},  # the text layer itself
    },
    "fill": {**CHANGED_LAYER, "selection": None},
    "draw_gradient": {
        **CHANGED_LAYER,
        "shape": "linear",
        "start": [0.0, 0.0],
        "end": [0.0, 512.0],
        "selection": None,
    },
    "add_layer": LAYER_DETAILS,
    "update_layer": LAYER_DETAILS,
    "delete_layer": {"image_id": 1, "deleted_layer_id": 9, "layer_count": 2},
    "duplicate_layer": {**LAYER_DETAILS, "layer_id": 10, "layer_name": "Hello copy"},
    "merge_down": LAYER_DETAILS,
    "adjust_colors": {**CHANGED_LAYER, "applied": ["brightness", "contrast"], "selection": None},
    "describe_filter": {
        "filter": "ripple",
        "settings": [
            {
                "name": "amplitude",
                "description": "Amplitude of the ripple",
                "kind": "number",
                "default": 25.0,
                "min": 0.0,
                "max": 1000.0,
            },
            {
                "name": "wave-type",
                "description": "Type of wave",
                "kind": "choice",
                "choices": ["sine", "triangle"],
                "default": "sine",
            },
        ],
    },
    "apply_filter": {
        **CHANGED_LAYER,
        "filter": "gaussian-blur",
        "settings": {"std-dev-x": 4},
        "wrap_edges": False,
        "selection": None,
    },
    "make_seamless": CHANGED_LAYER,
    "generate_map_set": {
        "image_id": 1,
        "width": 512,
        "height": 512,
        "strength": 10.0,
        "maps": {
            "albedo": {"layer_id": 2, "layer_name": "stone"},
            "height": {"layer_id": 11, "layer_name": "stone height"},
            "normal": {"layer_id": 12, "layer_name": "stone normal"},
            "roughness": {"layer_id": 13, "layer_name": "stone roughness"},
        },
    },
    "generate_texture": {
        **CHANGED_LAYER,
        "x": 0,
        "y": 0,
        "width": 512,
        "height": 512,
        "kind": "cell-noise",
        "settings": {},
        "seamless": True,
        "repeats_evenly": True,
        "colors": None,
        "selection": None,
    },
    "export_variants": {
        "image_id": 1,
        "files": [
            {"path": "C:/out/logo-16.png", "width": 16, "height": 16, "bytes": 512},
            {"path": "C:/out/favicon.ico", "sizes": [16, 32, 48], "bytes": 4096},
        ],
    },
    "save_palette": {
        "name": "Sunny",
        "colors": [{"name": "primary", "hex": "#ff6600"}],
        "replaced": False,
    },
    "get_palette": {
        "name": "Sunny",
        "editable": True,
        "colors": [{"name": "primary", "hex": "#ff6600"}],
    },
    "snap_to_palette": {
        **CHANGED_LAYER,
        "palette": "Sunny",
        "kind": "vector",
        "colors": {"fill_color": "#ff6600"},
        "selection": None,
    },
    "checkpoint": {
        "image_id": 1,
        "name": "before shadow",
        "replaced": False,
        "bytes": 5820,
        "checkpoints": [{"name": "before shadow", "time": "14:03:22", "bytes": 5820}],
    },
    "restore": {
        "image_id": 1,
        "name": "before shadow",
        "width": 512,
        "height": 512,
        "layers": [{"layer_id": 14, "layer_name": "logo"}, {"layer_id": 15, "layer_name": "bg"}],
        "selection": None,
    },
    "call_procedure": {"name": "gimp-image-flip", "returned": {}, "image_id": 1},
    "search_procedures": {
        "query": "drop shadow",
        "total": 1,
        "procedures": [
            {
                "name": "script-fu-drop-shadow",
                "description": "Add a drop shadow to the selected region (or alpha)",
                "menu": "Filters > Light and Shadow > Drop Shadow (legacy)",
            }
        ],
    },
}


def ok_reply(request: JsonDict, result: JsonDict) -> bytes:
    """The reply line for a command that worked, answering `request`."""
    return json.dumps({"id": request["id"], "ok": True, "result": result}).encode()


def error_reply(request: JsonDict, error: JsonDict) -> bytes:
    """The reply line for a command that failed, answering `request`."""
    return json.dumps({"id": request["id"], "ok": False, "error": error}).encode()


async def standard_reply(request: JsonDict) -> bytes | None:
    """Answer like the real bridge would, with canned results."""
    if request["cmd"] == "ping":
        return ok_reply(request, PING_RESULT)
    if request["cmd"] == "execute_python":
        return ok_reply(request, {"output": "hi\n", "result": 42})
    if request["cmd"] == "export_preview":
        result = export_preview_result(write_temp_png(PREVIEW_SIZE), PREVIEW_SIZE)
        for echoed in ("image_id", "layer_id", "checkpoint"):  # the bridge echoes what it exported
            if echoed in request["args"]:
                result[echoed] = request["args"][echoed]
        return ok_reply(request, result)
    if request["cmd"] == "get_image_state":
        return ok_reply(request, IMAGE_STATE_RESULT)
    if request["cmd"] == "create_canvas":
        return ok_reply(request, create_canvas_result(request["args"]))
    if request["cmd"] == "draw_shape":
        return ok_reply(request, DRAW_SHAPE_RESULT)
    if request["cmd"] in CANNED_RESULTS:
        return ok_reply(request, CANNED_RESULTS[request["cmd"]])
    error = {
        "type": "UnknownCommand",
        "message": f"unknown command {request['cmd']!r}",
        "hint": "known commands: the ones MockBridge answers",  # the bridge always sends a hint
    }
    return error_reply(request, error)


def replying_to(command: str, reply: ReplyFunction) -> ReplyFunction:
    """Answer `command` with `reply` and every other command like standard_reply."""

    async def answer(request: JsonDict) -> bytes | None:
        return await (reply if request["cmd"] == command else standard_reply)(request)

    return answer


FIRST_NEW_IMAGE = 5  # canvas_session: the id of the first image create_canvas makes


def canvas_session() -> ReplyFunction:
    """Standard replies, except that create_canvas really opens a new image.

    Each canvas gets the next id (FIRST_NEW_IMAGE, then 6, ...) and is listed in
    get_image_state's open_images from then on, like in GIMP. For the agent's rule that
    it judges only images the run made.
    """
    made: list[JsonDict] = []

    async def answer(request: JsonDict) -> bytes | None:
        args = request["args"]
        if request["cmd"] == "create_canvas":
            result = {**create_canvas_result(args), "image_id": FIRST_NEW_IMAGE + len(made)}
            size = {"width": args["width"], "height": args["height"]}
            made.append({"image_id": result["image_id"], "name": "[Untitled]", **size})
            return ok_reply(request, result)
        if request["cmd"] == "get_image_state" and "image_id" not in args:
            open_images = [*IMAGE_STATE_RESULT["open_images"], *made]
            return ok_reply(request, {**IMAGE_STATE_RESULT, "open_images": open_images})
        return await standard_reply(request)

    return answer


def image_state_after(calls: int, layers: list[JsonDict]) -> ReplyFunction:
    """get_image_state as standard for the first `calls` requests, then with these top layers.

    For the agent's layer checks: what GIMP shows before and after the model draws.
    """
    seen = 0

    async def answer(request: JsonDict) -> bytes:
        nonlocal seen
        seen += 1
        if seen <= calls:
            return ok_reply(request, IMAGE_STATE_RESULT)
        return ok_reply(request, {**IMAGE_STATE_RESULT, "layers": layers})

    return answer


class MockBridge:
    """Listens on 127.0.0.1 and answers each request line using `reply`.

    Use it with `async with MockBridge(reply) as bridge:` (like `await using` in C#):
    it starts listening on entry and always stops on exit, even if the test fails.
    """

    def __init__(self, reply: ReplyFunction = standard_reply) -> None:
        self.reply = reply
        self.requests: list[JsonDict] = []  # every request received, for tests to inspect
        self.port = 0
        self._server: asyncio.Server | None = None

    async def start(self, port: int = 0) -> None:
        """Start listening. Port 0 lets the OS pick a free port."""
        self._server = await asyncio.start_server(self._handle_client, "127.0.0.1", port)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        """Stop listening, like the bridge being stopped or GIMP quitting."""
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def __aenter__(self) -> "MockBridge":
        await self.start()
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.stop()

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            while line := await reader.readline():
                request = json.loads(line)
                self.requests.append(request)
                reply = await self.reply(request)
                if reply is None:
                    break
                writer.write(reply + b"\n")
                await writer.drain()
        except ConnectionError:
            pass  # the client gave up (e.g. it timed out); nothing to do
        finally:
            writer.close()
