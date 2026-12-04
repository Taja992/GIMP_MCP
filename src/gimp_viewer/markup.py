"""Small pieces of Streamlit Markdown the pages share: colored badges and code chips.

Streamlit colors `:green-badge[PASS]` from the active theme (theme.py), so a badge
looks right in dark and light. Plain strings, no Streamlit import: tested directly.
"""

from enum import StrEnum


class Tone(StrEnum):
    """What a badge means; the value is the Streamlit color that shows it."""

    GOOD = "green"
    BAD = "red"
    WARNING = "orange"
    NEUTRAL = "gray"


MARKDOWN_SPECIAL = "\\[]*_`~:"  # characters that would end a badge early or format its text


def plain(text: str) -> str:
    """Text shown as typed inside Markdown: special characters get a backslash."""
    return "".join(f"\\{char}" if char in MARKDOWN_SPECIAL else char for char in text)


def badge(text: str, tone: Tone) -> str:
    """A colored badge: PASS with Tone.GOOD gives ":green-badge[PASS]"."""
    return f":{tone}-badge[{plain(text)}]"


def chip(text: str) -> str:
    """A name in the code font on a soft background (tool names, model names)."""
    return f"`{text.replace('`', '')}`"
