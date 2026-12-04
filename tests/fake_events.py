"""Activity log events as the server and gimp-agent write them, for the readers' tests."""

import json

from gimp_mcp.activity import new_event


def line_of(event: dict) -> str:
    """One event as its log line (with the newline)."""
    return json.dumps(event) + "\n"


def tool_call(tool: str = "ping_gimp", **fields: object) -> dict:
    """A tool_call line; a quick successful call unless `fields` say otherwise."""
    defaults = {"args": {}, "ok": True, "error_type": None, "error_message": None}
    return new_event("tool_call", tool=tool, **(defaults | {"duration_ms": 12} | fields))


def agent_round(**fields: object) -> dict:
    """An agent_round line: round 1 of 3 on image 1, 23.4 s."""
    defaults = {
        "round": 1,
        "max_rounds": 3,
        "request": "a red circle",
        "note": "Drew it.",
        "image_id": 1,
    }
    return new_event("agent_round", **(defaults | {"duration_ms": 23_400} | fields))


def agent_phase(phase: str = "judging", number: int = 1) -> dict:
    """An agent_phase line: gimp-agent starts drawing or judging round `number` of 3."""
    return new_event("agent_phase", phase=phase, round=number, max_rounds=3)


def tools_listed(*tools: str) -> dict:
    """A tools_listed line: the tools an app was offered."""
    return new_event("tools_listed", tools=list(tools))
