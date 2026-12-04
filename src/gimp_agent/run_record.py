"""What a model run did, read from PydanticAI's message list: tool calls and tokens.

A PydanticAI run keeps every message it sent and got (like a chat transcript). The
draw step, the judge and experiments/lite_trial.py all read the same facts from it,
so the reading lives here once.

The token counts are the ones Ollama reported with each answer, not estimates.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pydantic_ai.messages import ModelMessage, ModelResponse, ToolReturnPart

# How PydanticAI marks a tool reply it couldn't run: bad arguments (the schema refused
# them) or an MCP error; the model is asked to call again.
REFUSED_OUTCOMES = ("retried", "failed")


class CallOutcome(StrEnum):
    """How one tool call went."""

    OK = "ok"
    REFUSED = "refused"  # never reached our tool: bad arguments
    FAILED = "failed"  # our tool ran and answered {"ok": false}


@dataclass(frozen=True)
class ToolCall:
    """One tool call that got an answer: which tool, and how it went."""

    name: str
    outcome: CallOutcome


@dataclass(frozen=True)
class Tokens:
    """Tokens a run used, summed over every model answer in it."""

    input_tokens: int
    output_tokens: int

    @property
    def total(self) -> int:
        """Input and output together."""
        return self.input_tokens + self.output_tokens


def is_failed_reply(content: Any) -> bool:  # noqa: ANN401  (a tool reply can be anything)
    """True for a tool reply with "ok": false (alone, or next to a picture)."""
    if isinstance(content, dict):
        return content.get("ok") is False
    if isinstance(content, list):
        return any(is_failed_reply(part) for part in content)
    return False


def call_outcome(part: ToolReturnPart) -> CallOutcome:
    """How the call behind this tool reply went."""
    if part.outcome in REFUSED_OUTCOMES:  # PydanticAI couldn't run the call
        return CallOutcome.REFUSED
    if is_failed_reply(part.content):  # our tool ran and said what was wrong
        return CallOutcome.FAILED
    return CallOutcome.OK


def tool_calls(messages: list[ModelMessage]) -> tuple[ToolCall, ...]:
    """Every tool call that got an answer, in order.

    Read from the replies, not the requests: a call cut off by a limit never got one.
    """
    return tuple(
        ToolCall(part.tool_name, call_outcome(part))
        for message in messages
        if not isinstance(message, ModelResponse)  # replies travel in the next request
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    )


def tokens_used(messages: list[ModelMessage]) -> Tokens:
    """The input and output tokens of every model answer in the run, added up."""
    answers = [message for message in messages if isinstance(message, ModelResponse)]
    return Tokens(
        input_tokens=sum(answer.usage.input_tokens for answer in answers),
        output_tokens=sum(answer.usage.output_tokens for answer in answers),
    )
