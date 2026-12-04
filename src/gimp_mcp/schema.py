"""Shorter tool schemas for the model: the tool list without pydantic's filler.

The client sends every tool's argument schema to the model with each request, so its
size is paid again and again (local models have small contexts). Pydantic writes some
parts the model doesn't need:
- a "title" for every argument ("Fill Color" for fill_color);
- for an optional argument (`x: int | None = None`), `"anyOf": [{"type": "integer"},
  {"type": "null"}]` plus `"default": null`, where `"type": "integer"` says the same:
  an argument left out of "required" is already optional.

compact_tool_list (middleware, like log_tool_calls in activity.py) removes them from
the tools/list reply. Only what the model reads changes: the SDK still checks every
argument against the full pydantic model, so ranges, patterns and a sent `null` work
as before. Like trimming the Swagger JSON in .NET while model validation stays.
"""

from typing import Any

from mcp.server.context import CallNext, HandlerResult, ServerRequestContext
from mcp.types import ListToolsResult

NULL = {"type": "null"}


def compact_schema(node: object) -> object:
    """A copy of a JSON schema without titles, null options and null defaults."""
    if isinstance(node, list):
        return [compact_schema(value) for value in node]
    if not isinstance(node, dict):
        return node
    kept = {key: value for key, value in node.items() if key != "title"}
    options = kept.get("anyOf")
    if isinstance(options, list) and NULL in options:
        others = [option for option in options if option != NULL]
        if len(others) == 1:
            del kept["anyOf"]
            kept.update(others[0])  # e.g. {"type": "integer", "minimum": 1} moves up a level
        else:
            kept["anyOf"] = others  # a real choice (int or "center") stays a choice
    if "default" in kept and kept["default"] is None:
        del kept["default"]
    return {key: compact_schema(value) for key, value in kept.items()}


async def compact_tool_list(
    ctx: ServerRequestContext[Any, Any], call_next: CallNext
) -> HandlerResult:
    """Middleware: shorten every tool's input schema in tools/list; pass the rest through.

    The SDK hands middleware the reply as it goes on the wire: a dict with camelCase
    keys ("inputSchema"). A pydantic result (allowed by HandlerResult) gets the same shape.
    """
    result = await call_next(ctx)
    if ctx.method != "tools/list":
        return result
    if isinstance(result, ListToolsResult):
        result = result.model_dump(mode="json", by_alias=True, exclude_none=True)
    if not isinstance(result, dict):
        return result
    tools = [
        {**tool, "inputSchema": compact_schema(tool["inputSchema"])}
        for tool in result.get("tools", [])
    ]
    return {**result, "tools": tools}
