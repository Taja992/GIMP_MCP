"""Prompt texts: ready-made instructions the user picks from the client's prompt menu.

A tool is something the model calls; a prompt is a template the *user* starts a chat
with. The server fills in the blanks and the client sends the text as the first message.
These are plain functions returning strings, so they are easy to test; server.py
registers them with @server.prompt().
"""

DEFAULT_ROUNDS = 3  # each round adds a preview image to the chat; small contexts fill fast
MAX_ROUNDS = 10

# Kept short on purpose: it stays in the chat for the whole task (DECISIONS.md).
CREATE_AND_REFINE = """\
Make this in GIMP: {brief}

Work in rounds of draw, look, check. You have at most {max_rounds} rounds.

1. Call get_image_state to see the open images. If none fits, create one with execute_python.
2. Draw with execute_python. Colors are hex only, like Gegl.Color.new("#ff8800"). \
Wrap each change in image.undo_group_start() and image.undo_group_end(), \
then call Gimp.displays_flush().
3. Look with get_preview. Judge the looks without the grid. \
To check or fix where something sits, call it again with grid=True: the numbers are image pixels. \
To see one layer alone, pass layer_id (ids come from get_image_state).
4. Check the preview. Write one line per item, PASS or FAIL with a short reason:
   - Brief: everything asked for is there, nothing extra.
   - Layout: shapes, sizes and positions are right.
   - Colors: the colors match what was asked.
   - Edges: clean, no stray marks, gaps or smudges.
   - Fit: nothing is cut off at the canvas edge, unless asked.
5. All PASS: stop. Otherwise fix only the FAIL items (step 2), then look and check again \
(steps 3 and 4). That is the next round.

After round {max_rounds}, stop even if something still fails. \
End with a short summary: what you made, the image id, and anything still wrong.
"""


def create_and_refine_text(brief: str, max_rounds: int = DEFAULT_ROUNDS) -> str:
    """The create_and_refine message, with the brief and round limit filled in."""
    return CREATE_AND_REFINE.format(brief=brief.strip(), max_rounds=max_rounds)
