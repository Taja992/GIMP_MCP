"""Fake model answers for the agent's tests (no Ollama needed)."""

from typing import Any

from gimp_mcp.guidance import CHECKS


def fake_verdict(
    failed: dict[str, str] | None = None, description: str = "a red circle"
) -> dict[str, Any]:
    """A judge answer: every check passes, except the ones in `failed` (name -> reason).

    The shape of judge.Verdict, as the model would write it (json.dumps it to send it).
    """
    failed = failed or {}
    checks = {
        name: {"reason": failed.get(name, "looks right"), "passed": name not in failed}
        for name, _ in CHECKS
    }
    return {"description": description, "differences": [], **checks}
