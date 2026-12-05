"""The draw step: the model makes one drawing attempt in GIMP through our MCP server.

The model gets some of our server's tools (the server itself: gimp_client.py) plus one
of the agent's own, remove_my_layer. Python decides when to draw, look and stop; this
step only draws.
"""

from dataclasses import dataclass
from typing import Any

from pydantic_ai import (
    Agent,
    OutputTokenLimitExceeded,
    RunContext,
    UnexpectedModelBehavior,
    UsageLimitExceeded,
    capture_run_messages,
)
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.models import Model
from pydantic_ai.settings import ModelSettings
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import ToolsetTool, WrapperToolset
from pydantic_ai.usage import UsageLimits

from gimp_agent.gimp_client import remove_layer
from gimp_agent.run_record import Tokens, ToolCall, tokens_used, tool_calls

# Only what drawing needs; Python pings and takes the judge's preview itself. A short
# tool list helps small models pick the right tool. execute_python stays as a fallback
# for what the tools can't do (owner's choice).
DRAW_TOOLS = {"create_canvas", "draw_shape", "add_text", "get_image_state", "execute_python"}
MAX_TOOL_CALLS = 8  # per draw step, so a confused model can't loop forever
# Per answer. Drawing code is ~400 tokens; without a cap one runaway answer once filled
# the whole 16k context and crashed the run.
MAX_ANSWER_TOKENS = 2000

DRAW_INSTRUCTIONS = """\
You make pictures in a running GIMP 3.2 by calling tools.
Make one attempt at the request, then reply with one short sentence saying what you did.

- create_canvas makes a new image; choose its size, e.g. 512 x 512.
- draw_shape draws one shape on its own new layer. Give each part a name, e.g. "left eye".
  rectangle and ellipse: x, y is the top-left corner of the shape's box (not its
  center), then width and height. To center a W x H shape:
  x = (image width - W) / 2 and y = (image height - H) / 2.
  line, polygon, curve and closed_curve: points [[x, y], ...] the shape goes through.
- add_text puts text on its own new layer.
- Pixels, with (0, 0) at the top-left corner. Colors are hex only, like "#ff0000".
- These tools send back a picture. If a call fails, read the error and fix the call.
- remove_my_layer removes a layer you made, so you can draw that part again.
- get_image_state lists the open images and their layers.
- execute_python runs GIMP 3 Python, only for what the other tools can't do (like a
  gradient). Gimp, Gegl and Gio are imported; GIMP 2 code (gimpfu, pdb) doesn't work.
"""


def refusal(kind: str, message: str, hint: str) -> dict[str, Any]:
    """A reply in the server's error shape: {"ok": false, "error": {type, message, hint}}.

    The agent's own refusals use it too, so run_record counts them as failed calls.
    """
    return {"ok": False, "error": {"type": kind, "message": message, "hint": hint}}


REMOVE_LAYER_REFUSED = refusal(
    "Refused",
    "Don't remove layers with execute_python.",
    "To draw a part again, call remove_my_layer with its layer id.",
)


@dataclass(frozen=True)
class DrawAttempt:
    """What one draw step did: the model's note, its tool calls and the tokens it used."""

    note: str  # the model's one-line note, or why the attempt was cut off
    tool_calls: tuple[ToolCall, ...]
    tokens: Tokens


@dataclass(frozen=True)
class DrawDeps:
    """What the agent's own tool needs: the server, and the layers that aren't the model's."""

    server: MCPToolset
    protected: frozenset[int]  # layers that existed before the run: never removed


draw_agent = Agent(deps_type=DrawDeps, instructions=DRAW_INSTRUCTIONS)


@draw_agent.tool
async def remove_my_layer(ctx: RunContext[DrawDeps], layer_id: int) -> dict[str, Any]:
    """Remove a layer you made in this task, to draw that part again.

    Replies in the server's shape ({"ok": ...}), so a refusal counts as a failed call.

    Args:
        ctx: The run's DrawDeps (PydanticAI fills it in; the model doesn't see it).
        layer_id: The layer to remove (from a draw_shape or add_text reply).
    """
    if layer_id in ctx.deps.protected:
        return refusal(
            "Refused",
            f"Layer {layer_id} was there before you started.",
            "Don't change it: draw on your own layers instead.",
        )
    if not await remove_layer(ctx.deps.server, layer_id):
        return refusal(
            "LayerNotFound",
            f"There is no layer {layer_id}.",
            "Use a layer id from a draw_shape or add_text reply.",
        )
    return {"ok": True, "result": {"removed": layer_id}, "note": "Now draw that part again."}


@dataclass
class WithoutLayerRemoval(WrapperToolset[Any]):
    """Refuses execute_python code that removes layers.

    Removing goes through remove_my_layer, which knows which layers are the model's
    (layers that were there before the run must never be removed: owner's rule).
    """

    async def call_tool(
        self, name: str, tool_args: dict[str, Any], ctx: RunContext[Any], tool: ToolsetTool[Any]
    ) -> Any:  # noqa: ANN401  (whatever the tool returns, as the base class says)
        """Run the tool call, unless it is execute_python code that removes a layer."""
        if name == "execute_python" and "remove_layer" in str(tool_args.get("code", "")):
            return REMOVE_LAYER_REFUSED
        return await super().call_tool(name, tool_args, ctx, tool)


def is_draw_tool(ctx: RunContext[Any], tool: ToolDefinition) -> bool:
    """Toolset filter: True for the server tools the drawing model may use."""
    return tool.name in DRAW_TOOLS


def draw_prompt(
    request: str,
    fails: dict[str, str],
    image_id: int | None = None,
    own_layers: dict[int, str] | None = None,
) -> str:
    """The message for the drawing model: the request, plus what failed last round.

    From round 2 on it names the image to fix (the model tended to start a new image
    every round; earlier attempts stay open in GIMP as history, owner's choice) and
    the layers the model made, which it may remove and draw again.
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
                f"\n\nWork on image {image_id}: give image_id={image_id} to draw_shape and "
                "add_text. Don't make a new canvas."
            )
        if own_layers:
            listed = ", ".join(f'{layer_id} "{name}"' for layer_id, name in own_layers.items())
            prompt += (
                f"\n\nLayers you made: {listed}. To redo a part, remove its layer with "
                "remove_my_layer, then draw it again."
            )
    return prompt


async def draw(
    request: str,
    fails: dict[str, str],
    *,
    server: MCPToolset,
    model: Model,
    protected: frozenset[int],
    thinking: bool = False,
    image_id: int | None = None,
    own_layers: dict[int, str] | None = None,
) -> DrawAttempt:
    """Let the model make one drawing attempt: its note, tool calls and tokens.

    Args:
        request: What the user asked for, e.g. "a red circle in the middle".
        fails: Failed checks from the last round (name -> reason); empty in round 1.
        server: Our MCP server, already opened with `async with`.
        model: The model to ask (Ollama for real, a fake in tests).
        thinking: Let the model think before answering (slower).
        image_id: The image to fix (from round 2 on); None in round 1.
        own_layers: Layers the model made in earlier rounds (id -> name).
        protected: Layers that existed before the run; remove_my_layer refuses them.
    """
    # capture_run_messages keeps the messages even when the run stops with an exception,
    # so a cut-off attempt still reports what it called.
    with capture_run_messages() as messages:
        try:
            result = await draw_agent.run(
                draw_prompt(request, fails, image_id, own_layers),
                model=model,
                deps=DrawDeps(server, protected),
                toolsets=[WithoutLayerRemoval(server.filtered(is_draw_tool))],
                usage_limits=UsageLimits(tool_calls_limit=MAX_TOOL_CALLS),
                model_settings=ModelSettings(thinking=thinking, max_tokens=MAX_ANSWER_TOKENS),
            )
            note = result.output
        # None is fatal: whatever got drawn is still in GIMP, and the judge will look at it.
        except UsageLimitExceeded:
            note = f"Stopped after {MAX_TOOL_CALLS} tool calls."
        # OutputTokenLimitExceeded is a kind of UnexpectedModelBehavior, so it must come
        # first: Python takes the first matching except and never warns about the order.
        except OutputTokenLimitExceeded:
            note = f"Stopped: an answer passed {MAX_ANSWER_TOKENS} tokens."
        except UnexpectedModelBehavior:  # e.g. an empty answer, twice: it crashed an eval run
            note = "Stopped: the model gave no usable answer."
    return DrawAttempt(note, tool_calls(messages), tokens_used(messages))
