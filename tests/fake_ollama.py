"""A fake Ollama for tests: answers /api/show, /api/pull, /api/create, /api/ps and /api/tags.

Plugged into httpx2 with MockTransport (like a fake HttpMessageHandler in C#), so the
code under test makes its normal requests without a real Ollama.
"""

import json

import httpx2

VISION_MODEL = ["completion", "vision", "tools"]  # capabilities of a model that fits
MODEL_FILE_BYTES = 6_190_971_811  # what /api/tags lists for every model (qwen3-vl:8b's file)
QWEN3_VL_LAYOUT = {  # the part of /api/show's model_info that the memory estimate reads
    "general.architecture": "qwen3vl",
    "qwen3vl.block_count": 36,
    "qwen3vl.attention.head_count_kv": 8,
    "qwen3vl.attention.key_length": 128,
    "qwen3vl.attention.value_length": 128,
}
QWEN3_VL_CONTEXT_BYTES = 36 * 8 * (128 + 128) * 16384 * 2  # 2.4 GB for 16k tokens


def unreachable() -> httpx2.MockTransport:
    """A transport that can't connect, like an Ollama that isn't running."""

    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("connection refused", request=request)

    return httpx2.MockTransport(refuse)


class FakeOllama:
    """Knows some models (name -> capabilities); pull and create add more.

    `broken` maps a path to the reply it gives instead, like a sick Ollama:
    {"/api/show": httpx2.Response(500, text="busy")}.
    """

    def __init__(
        self,
        models: dict[str, list[str]] | None = None,
        downloadable: dict[str, list[str]] | None = None,
        broken: dict[str, httpx2.Response] | None = None,
        loaded: dict[str, int] | None = None,
    ) -> None:
        self.models = dict(models or {})
        self.downloadable = dict(downloadable or {})  # what /api/pull can fetch
        self.broken = dict(broken or {})
        self.loaded = dict(loaded or {})  # name -> bytes, what /api/ps lists as loaded
        self.requests: list[tuple[str, dict]] = []  # (path, body) of every request
        self.transport = httpx2.MockTransport(self.handle)

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content) if request.content else {}  # GETs have no body
        self.requests.append((request.url.path, body))
        if request.url.path in self.broken:
            return self.broken[request.url.path]
        if request.url.path == "/api/ps":
            listed = [{"name": name, "size": size} for name, size in self.loaded.items()]
            return httpx2.Response(200, json={"models": listed})
        if request.url.path == "/api/tags":
            listed = [{"name": name, "size": MODEL_FILE_BYTES} for name in self.models]
            return httpx2.Response(200, json={"models": listed})
        name = body["model"]
        if request.url.path == "/api/show":
            if name not in self.models:
                return httpx2.Response(404, json={"error": f"model '{name}' not found"})
            return httpx2.Response(
                200, json={"capabilities": self.models[name], "model_info": QWEN3_VL_LAYOUT}
            )
        if request.url.path == "/api/pull":
            return self.pull(name)
        if request.url.path == "/api/create":
            self.models[name] = self.models[body["from"]]  # a copy can do what its base can
            return httpx2.Response(200, json={"status": "success"})
        return httpx2.Response(404, json={"error": "unknown path"})

    def pull(self, name: str) -> httpx2.Response:
        """Stream progress lines like Ollama: one JSON object per line."""
        if name not in self.downloadable:
            lines = [{"error": "pull model manifest: file does not exist"}]
        else:
            self.models[name] = self.downloadable[name]
            lines = [
                {"status": "pulling manifest"},
                *({"status": "pulling 1a2b", "total": 100, "completed": c} for c in (0, 35, 100)),
                {"status": "success"},
            ]
        return httpx2.Response(200, content="\n".join(json.dumps(line) for line in lines))
