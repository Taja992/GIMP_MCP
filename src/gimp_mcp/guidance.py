"""What the model is told about working in rounds: change, look, check, fix.

No menu needed: the server sends these texts on its own. instructions_text() goes
to the app when it connects (some apps put it in the model's background rules);
checklist_text() rides along with every get_preview reply, and auto_preview_text()
with the picture execute_python sends back after a run (every app shows tool replies). The planned Ollama agent (PLAN Phase 2b) will reuse CHECKS and
max_rounds_from_env(), so both ways of looping check the same things.
"""

import logging
import os

ROUNDS_SETTING = "GIMP_MCP_MAX_ROUNDS"
DEFAULT_ROUNDS = 3  # each round adds a preview image to the chat; small contexts fill fast
MAX_ROUNDS = 10

# What a finished picture must pass: (name, what it means). Data, not prose, so the
# agent can build its JSON PASS/FAIL answer from the same list later.
CHECKS: tuple[tuple[str, str], ...] = (
    ("brief", "everything asked for is there, nothing extra"),
    ("layout", "shapes, sizes and positions are right"),
    ("colors", "the colors match what was asked"),
    ("edges", "clean, no stray marks, gaps or smudges"),
    ("fit", "nothing is cut off at the canvas edge, unless asked"),
)

logger = logging.getLogger(__name__)


def max_rounds_from_env() -> int:
    """Read GIMP_MCP_MAX_ROUNDS: a whole number from 1 to MAX_ROUNDS, default 3.

    A bad value falls back to the default with a warning on stderr (the app's log),
    rather than stopping the server: a server that won't start just looks broken.
    "5.0" counts as 5, in case an app writes numbers that way.
    """
    value = os.environ.get(ROUNDS_SETTING, "").strip()
    if not value:
        return DEFAULT_ROUNDS
    try:
        number = float(value)
    except ValueError:
        number = 0.0  # not a number at all: treated like any other bad value
    if number.is_integer() and 1 <= number <= MAX_ROUNDS:
        return int(number)
    logger.warning(
        "%s=%r is not a whole number from 1 to %d; using %d.",
        ROUNDS_SETTING,
        value,
        MAX_ROUNDS,
        DEFAULT_ROUNDS,
    )
    return DEFAULT_ROUNDS


def checks_text() -> str:
    """The checks as one line: "brief (everything asked for...); layout (...); ..."."""
    return "; ".join(f"{name} ({meaning})" for name, meaning in CHECKS)


def checklist_text(max_rounds: int) -> str:
    """The "next" line added to get_preview replies. Short: it repeats every preview."""
    return (
        "If you just changed the image, check this preview against the request. "
        f"Write PASS or FAIL with a short reason for each: {checks_text()}. "
        "All PASS: stop and tell the user. Otherwise fix only the FAIL items and preview "
        f"again. After round {max_rounds} (a round = change, preview, check), stop and "
        "tell the user what still fails."
    )


def auto_preview_text(image_id: int, max_rounds: int) -> str:
    """The "next" line for the picture execute_python sends back after a run.

    The server can't tell which image the code changed, so it shows the newest one
    and says so: the model can ask for the right image if it worked on another.
    """
    return (
        f"The picture shows image {image_id}, the newest open image; if you changed "
        "another image, call get_preview with its image_id. " + checklist_text(max_rounds)
    )


def instructions_text(max_rounds: int) -> str:
    """The server instructions sent when an app connects."""
    return f"""\
Drive a live GIMP 3.2 instance. Call ping_gimp first to check the connection.

Work in rounds whenever a request changes an image, at most {max_rounds} rounds:
1. Call get_image_state to see the open images and layer ids.
2. Make the change with execute_python. Colors are hex only, like \
Gegl.Color.new("#ff8800"). Wrap each change in image.undo_group_start() and \
image.undo_group_end(), then call Gimp.displays_flush().
3. Look at the picture execute_python sends back. For a bigger view or another \
image, call get_preview; judge the looks without the grid, and use grid=True only to \
check or fix positions (its numbers are image pixels). layer_id shows one layer alone.
4. Write PASS or FAIL with a short reason for each: {checks_text()}.
5. All PASS: stop. Otherwise fix only the FAIL items (step 2) and look again \
(step 3): that is the next round. After \
round {max_rounds}, stop even if something fails, and tell the user what is still wrong."""
