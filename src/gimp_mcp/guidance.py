"""What the model is told about working in rounds: change, look, check, fix.

No menu needed: the server sends these texts on its own. instructions_text() goes
to the app when it connects (some apps put it in the model's background rules);
checklist_text() rides along with every get_preview reply, and auto_preview_text()
with the picture execute_python and draw_shape send back (every app shows tool replies).
gimp-agent reuses CHECKS and the same round setting (config.max_rounds_from_env()),
so both ways of looping check the same things. Plain text only: no settings, no MCP.
"""

# What a finished picture must pass: (name, what it means). Data, not prose, so the
# agent builds its JSON PASS/FAIL answer (judge.Verdict) from the same list.
CHECKS: tuple[tuple[str, str], ...] = (
    ("brief", "everything asked for is there, nothing extra"),
    ("layout", "shapes, sizes and positions are right"),
    ("colors", "the colors match what was asked"),
    ("edges", "clean, no stray marks, gaps or smudges"),
    ("fit", "nothing is cut off at the canvas edge, unless asked"),
)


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


def auto_preview_text(image_id: int, max_rounds: int, *, newest: bool) -> str:
    """The "next" line for the picture a tool sends back after changing an image.

    newest=True: execute_python can't tell which image the code changed, so it shows
    the newest one and says so: the model can ask for the right image if it worked on
    another. newest=False: the tool knows which image it changed (draw_shape).
    """
    if newest:
        shows = (
            f"The picture shows image {image_id}, the newest open image; if you changed "
            "another image, call get_preview with its image_id. "
        )
    else:
        shows = f"The picture shows image {image_id}, which you just changed. "
    return shows + checklist_text(max_rounds)


def instructions_text(max_rounds: int) -> str:
    """The server instructions sent when an app connects."""
    return f"""\
Drive a live GIMP 3.2 instance. Call ping_gimp first to check the connection.

Work in rounds whenever a request changes an image, at most {max_rounds} rounds:
1. Call get_image_state to see the open images and layer ids.
2. Make the change: create_canvas or open_image to start; draw_shape for rectangles, \
ellipses, lines, polygons and smooth curves through points, add_text for text (each on \
its own new layer, so one part can be fixed alone), draw_gradient for color blends; \
add_layer, update_layer (name, opacity, visibility, blend mode, place, stack order), \
delete_layer, duplicate_layer and merge_down for layers; transform_layer to scale, rotate, \
flip or crop a layer; resize_canvas for more room; select_region or select_by_color \
to pick an area, then fill to paint it (a selection also limits execute_python edits); \
adjust_colors for brightness, contrast, hue, levels, curves and more; apply_filter for \
blurs, noise, distortions and effects (describe_filter lists a filter's settings); \
export_image to save the result; \
execute_python for anything else. Colors are hex only, like "#ff8800". In \
execute_python, wrap each change in image.undo_group_start() and \
image.undo_group_end(), then call Gimp.displays_flush().
3. Look at the picture a changing tool sends back. For a bigger view or another \
image, call get_preview; judge the looks without the grid, and use grid=True only to \
check or fix positions (its numbers are image pixels). layer_id shows one layer alone.
4. Write PASS or FAIL with a short reason for each: {checks_text()}.
5. All PASS: stop. Otherwise fix only the FAIL items (step 2) and look again \
(step 3): that is the next round. After \
round {max_rounds}, stop even if something fails, and tell the user what is still wrong."""
