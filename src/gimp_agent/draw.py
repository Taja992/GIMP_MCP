"""The draw step: the model makes one drawing attempt in GIMP through our MCP server.

gimp-agent is just another MCP client: it starts our server as a child process (like
Claude Desktop does) and lets the model use two of its tools. Python decides when to
draw, look and stop; this step only draws.
"""

import os
import sys
from typing import Any

from fastmcp.client.transports import StdioTransport
from pydantic_ai import Agent, OutputTokenLimitExceeded, RunContext, UsageLimitExceeded
from pydantic_ai.mcp import CallToolFunc, MCPToolset, ToolResult
from pydantic_ai.models import Model
from pydantic_ai.settings import ModelSettings
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.usage import UsageLimits

# Only what drawing needs; Python pings and takes the judge's preview itself. A short
# tool list helps small models pick the right tool.
DRAW_TOOLS = {"execute_python", "get_image_state"}
MAX_TOOL_CALLS = 8  # per draw step, so a confused model can't loop forever
# Per answer. Drawing code is ~400 tokens; without a cap one runaway answer once filled
# the whole 16k context and crashed the run.
MAX_ANSWER_TOKENS = 2000

DRAW_INSTRUCTIONS = """\
You make pictures in a running GIMP 3.2 by calling execute_python with Python code.
Make one attempt at the request, then reply with one short sentence saying what you did.

GIMP 3 rules (GIMP 2 code such as gimpfu or pdb.gimp_* does not work):
- Gimp, Gegl and Gio are already imported.
- New image:
    image = Gimp.Image.new(512, 512, Gimp.ImageBaseType.RGB)
    layer = Gimp.Layer.new(image, "Background", 512, 512, Gimp.ImageType.RGB_IMAGE,
                           100.0, Gimp.LayerMode.NORMAL)
    image.insert_layer(layer, None, 0)
    layer.fill(Gimp.FillType.WHITE)
- An image that is already open: image = Gimp.get_images()[0] (newest first).
  get_image_state lists the open images and their layer ids.
- Colors are hex only: Gimp.context_set_foreground(Gegl.Color.new("#ff0000")).
- Shapes: select, fill, then clear the selection:
    image.select_ellipse(Gimp.ChannelOps.REPLACE, x, y, width, height)
    layer.edit_fill(Gimp.FillType.FOREGROUND)
    Gimp.Selection.none(image)
  image.select_rectangle takes the same arguments.
- Pixels, with (0, 0) at the top-left corner. x, y is the top-left corner of the
  shape's box, not its center: to center a W x H shape, use
  x = (image width - W) / 2 and y = (image height - H) / 2.
- Wrap each change in image.undo_group_start() and image.undo_group_end(),
  then call Gimp.displays_flush().
- execute_python sends back a picture of the newest image. If your code failed,
  read the error and fix the code.
"""

draw_agent = Agent(instructions=DRAW_INSTRUCTIONS)


async def without_checklist(
    ctx: RunContext[Any], call_tool: CallToolFunc, name: str, args: dict[str, Any]
) -> ToolResult:
    """Run the tool, then drop the "next" checklist text from its reply.

    The server adds it for chat apps, where the model must judge its own work. Here a
    separate judge step does that, so the drawing model only draws.
    """
    return drop_next(await call_tool(name, args))


def drop_next(result: ToolResult) -> ToolResult:
    """The same tool result without a "next" field.

    PydanticAI has already turned the server's JSON text into a dict; a reply with a
    picture is a list like [picture, dict].
    """
    if isinstance(result, list):
        return [drop_next(part) for part in result]
    if isinstance(result, dict):
        return {key: value for key, value in result.items() if key != "next"}
    return result


def gimp_server() -> MCPToolset:
    """Our MCP server, started as a child process when the toolset is opened.

    Use it with `async with gimp_server() as server:`. It gets a copy of this process's
    environment, so settings like GIMP_MCP_PORT reach it. Python in GIMP is always allowed:
    the agent draws with execute_python.
    """
    env = {**os.environ, "GIMP_MCP_ALLOW_PYTHON": "1"}
    transport = StdioTransport(command=sys.executable, args=["-m", "gimp_mcp.server"], env=env)
    return MCPToolset(transport, process_tool_call=without_checklist)


def is_draw_tool(ctx: RunContext[Any], tool: ToolDefinition) -> bool:
    """Toolset filter: True for the tools the drawing model may use."""
    return tool.name in DRAW_TOOLS


def draw_prompt(request: str, fails: dict[str, str], image_id: int | None = None) -> str:
    """The message for the drawing model: the request, plus what failed last round.

    From round 2 on it names the image to fix: the model tended to start a new image
    every round (earlier attempts stay open in GIMP as history; owner's choice).
    """
    prompt = f"Make this in GIMP: {request}"
    if fails:
        problems = "\n".join(f"- {name}: {reason}" for name, reason in fails.items())
        prompt += (
            "\n\nA check found these problems. Fix only these, and keep everything else "
            f"as it is:\n{problems}"
        )
        if image_id is not None:
            prompt += (
                f"\n\nWork on image {image_id}; don't make a new image:\n"
                f"    image = Gimp.Image.get_by_id({image_id})\n"
                "    layer = image.get_layers()[0]  # its top layer\n"
                "If image.is_valid() is False, it was closed: then make a new one."
            )
    return prompt


async def draw(
    request: str,
    fails: dict[str, str],
    server: MCPToolset,
    model: Model,
    thinking: bool = False,
    image_id: int | None = None,
) -> str:
    """Let the model make one drawing attempt; return its short note on what it did.

    Args:
        request: What the user asked for, e.g. "a red circle in the middle".
        fails: Failed checks from the last round (name -> reason); empty in round 1.
        server: Our MCP server, already opened with `async with`.
        model: The model to ask (Ollama for real, a fake in tests).
        thinking: Let the model think before answering (slower).
        image_id: The image to fix (from round 2 on); None in round 1.
    """
    try:
        result = await draw_agent.run(
            draw_prompt(request, fails, image_id),
            model=model,
            toolsets=[server.filtered(is_draw_tool)],
            usage_limits=UsageLimits(tool_calls_limit=MAX_TOOL_CALLS),
            model_settings=ModelSettings(thinking=thinking, max_tokens=MAX_ANSWER_TOKENS),
        )
    # Neither is fatal: whatever got drawn is still in GIMP, and the judge will look at it.
    except UsageLimitExceeded:
        return f"Stopped after {MAX_TOOL_CALLS} tool calls."
    except OutputTokenLimitExceeded:
        return f"Stopped: an answer passed {MAX_ANSWER_TOKENS} tokens."
    return result.output
