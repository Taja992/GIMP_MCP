"""gimp-agent --setup: make the chosen model ready, for any Ollama model.

Plain code, no LLM, three requests to Ollama's own API:
1. /api/show: is the chosen model installed?
2. /api/pull: if not, download it, printing progress (6 GB can take a while).
3. /api/create: make a copy "<model>-16k" with a bigger context. A copy shares the
   model's files on disk, so it takes no extra space.
Then it runs the normal model check on the copy.
"""

import json

import httpx2

from gimp_agent.model_check import (
    CONTEXT_TOKENS,
    NEEDED_CAPABILITIES,
    TIMEOUT_SECONDS,
    ModelCheck,
    Needs,
    Report,
    cant_reach,
    check_model,
    context_copy_name,
    unexpected_answer,
)

# Connecting must be quick, but a download sends progress lines for minutes: no read limit.
SETUP_TIMEOUT = httpx2.Timeout(TIMEOUT_SECONDS, read=None)
PROGRESS_STEP = 10  # report download progress every 10 percent


def setup_model(
    model: str,
    *,
    ollama_url: str,
    report: Report = print,
    transport: httpx2.BaseTransport | None = None,
    needs: Needs = NEEDED_CAPABILITIES,
) -> ModelCheck:
    """Download `model` if needed, make its bigger-context copy, then check the copy.

    Args:
        model: The chosen Ollama model, e.g. "qwen3-vl:8b-instruct".
        ollama_url: Ollama's address, e.g. "http://localhost:11434".
        report: Called with each progress line.
        transport: Tests pass a fake one; None means real network requests.
        needs: What the model must do (see check_model).
    """
    copy = context_copy_name(model)
    try:
        with httpx2.Client(
            base_url=ollama_url, timeout=SETUP_TIMEOUT, transport=transport
        ) as client:
            shown = client.post("/api/show", json={"model": model})
            if shown.status_code not in (200, 404):  # 200 installed, 404 not yet
                return unexpected_answer(shown)
            if shown.status_code == 404:
                report(f"Downloading {model}...")
                error = _pull(client, model, report)
                if error:
                    return ModelCheck(
                        ok=False,
                        message=f"Ollama couldn't download {model}: {error}. "
                        "Check the name on https://ollama.com/library.",
                    )
            report(f"Making {copy} with {CONTEXT_TOKENS} tokens of context...")
            response = client.post(
                "/api/create",
                json={
                    "model": copy,
                    "from": model,
                    "parameters": {"num_ctx": CONTEXT_TOKENS},
                    "stream": False,
                },
            )
            if response.status_code != 200:
                return ModelCheck(
                    ok=False,
                    message=f"Ollama couldn't make {copy}: {response.text.strip()}",
                )
    except httpx2.TransportError:
        return cant_reach(ollama_url)
    return check_model(model, ollama_url=ollama_url, transport=transport, needs=needs)


def _pull(client: httpx2.Client, model: str, report: Report) -> str | None:
    """Download a model, reporting progress. Returns Ollama's error message, or None.

    Ollama streams one JSON object per line: {"status": "pulling 1a2b...", "total": N,
    "completed": M}, ..., {"status": "success"}; a failure is {"error": "..."}.
    """
    last_status, last_percent = "", -PROGRESS_STEP
    with client.stream("POST", "/api/pull", json={"model": model}) as response:
        for line in response.iter_lines():
            if not line.strip():
                continue
            try:
                update = json.loads(line)
            except ValueError:  # e.g. an error page instead of progress lines
                update = None
            if not isinstance(update, dict):
                return f"it answered {response.status_code} with {line.strip()[:200]!r}"
            if "error" in update:
                return update["error"]
            status = update.get("status", "")
            if status != last_status:  # a new phase: report it once
                last_status, last_percent = status, -PROGRESS_STEP
                report(f"  {status}")
            total, completed = update.get("total"), update.get("completed")
            if total and completed is not None:
                percent = completed * 100 // total
                if percent >= last_percent + PROGRESS_STEP:
                    last_percent = percent - percent % PROGRESS_STEP
                    report(f"    {last_percent}%")
    return None
