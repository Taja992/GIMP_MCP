"""What the model is told about working in rounds: change, look, check, fix.

No menu needed: the server sends these texts on its own. instructions_text() goes
to the app when it connects (some apps put it in the model's background rules);
checklist_text() rides along with every get_preview reply, and auto_preview_text()
with the picture every changing tool sends back (every app shows tool replies).
gimp-agent reuses CHECKS and the same round setting (config.max_rounds_from_env()),
so both ways of looping check the same things. Plain text only: no settings, no MCP
(the profile arrives as an argument). texture_check_text() adds the texture tools' own
check (seams, size) to their "next".
"""

from collections.abc import Mapping

from gimp_mcp.config import LITE, Profile
from gimp_mcp.geometry import is_power_of_two, nearest_power_of_two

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


def auto_preview_text(image_id: int, max_rounds: int, *, newest: bool, placed: str = "") -> str:
    """The "next" line for the picture a tool sends back after changing an image.

    newest=True: execute_python can't tell which image the code changed, so it shows
    the newest one and says so: the model can ask for the right image if it worked on
    another. newest=False: the tool knows which image it changed (draw_shape).
    placed: placement_text() for a shape or text, put before the checklist it informs.
    """
    if newest:
        shows = (
            f"The picture shows image {image_id}, the newest open image; if you changed "
            "another image, call get_preview with its image_id. "
        )
    else:
        shows = f"The picture shows image {image_id}, which you just changed. "
    return shows + (placed + " " if placed else "") + checklist_text(max_rounds)


def placement_text(box: Mapping[str, int], width: int, height: int) -> str:
    """Where a shape or text landed, next to the canvas center, for the "layout" check.

    The lite trial showed small models write PASS for misplaced parts they can't see
    (eyes on the mouth, a "centered" title starting at the middle), both times because
    they gave a center where x, y mean the top-left corner. Numbers they can compare.
    """
    left, top = box["x"], box["y"]
    right, bottom = left + box["width"], top + box["height"]
    return (
        f"It landed at x {left}-{right}, y {top}-{bottom} (center {(left + right) // 2}, "
        f"{(top + bottom) // 2}) on the {width}x{height} canvas (center {width // 2}, "
        f"{height // 2}). Compare these numbers with the request before judging: x, y "
        "are the top-left corner, not the center."
    )


def texture_check_text(width: int, height: int) -> str:
    """The extra "next" line for texture tools: look for seams; suggest a power-of-two size.

    Replaces a separate make_texture prompt (prompts only run when the user picks them).
    The size is only a suggestion: Blender takes any size (owner's choice, DECISIONS.md).
    """
    text = (
        "Texture check: call get_preview with tiles=2 and look where the copies meet: "
        "a line or a jump there is a seam, and a spot that catches the eye repeats."
    )
    if not (is_power_of_two(width) and is_power_of_two(height)):
        text += (
            f" The size {width}x{height} is not a power of two: Blender takes it, but game "
            "engines and texture compression prefer sizes like 512, 1024 or 2048 "
            f"(nearest: {nearest_power_of_two(width)}x{nearest_power_of_two(height)}); "
            "if that matters, start with create_canvas at that size."
        )
    return text


def map_set_text(layer_ids: dict[str, int]) -> str:
    """The "next" line for generate_map_set: what the picture shows, how to check and export.

    layer_ids: map kind ("albedo", "height", "normal", "roughness") -> layer id.
    """
    listed = ", ".join(f"{kind} {layer_id}" for kind, layer_id in layer_ids.items())
    return (
        f"The picture is the normal map alone (layer {layer_ids['normal']}). The maps are "
        f"hidden layers above the albedo (layer ids: {listed}); look at each with "
        "get_preview(layer_id=..., tiles=2). For Blender, save each with "
        'export_image(layer_id=..., path="<folder>/<name>_albedo.png"), then _height, '
        "_normal and _roughness. The normal map is OpenGL style (green up), as Blender "
        "expects; if the bumps look too flat or too harsh, delete the maps "
        "(delete_layer) and run generate_map_set again with another strength."
    )


# Step 2 of the server instructions, per profile: the tools to make a change with.
FULL_STEP_2 = """\
2. Make the change: create_canvas or open_image to start; draw_shape for rectangles, \
ellipses, lines, polygons and smooth curves through points (vector=true keeps logo \
shapes sharp at any size), add_text for text (each on \
its own new layer, so one part can be fixed alone), draw_gradient for color blends; \
add_layer, update_layer (name, opacity, visibility, blend mode, place, stack order), \
delete_layer, duplicate_layer and merge_down for layers; transform_layer to scale, rotate, \
flip or crop a layer; resize_canvas for more room; select_region or select_by_color \
to pick an area, then fill to paint it (a selection also limits execute_python edits); \
adjust_colors for brightness, contrast, hue, levels, curves and more; apply_filter for \
blurs, noise, distortions and effects (describe_filter lists a filter's settings); \
for repeating textures, generate_texture (noise, cells, plasma, checkerboard...), \
make_seamless and generate_map_set (height, normal and roughness maps); save_palette, \
get_palette and snap_to_palette for brand colors; when the user asks to save, \
export_image (also .svg) or export_variants (logo sizes, favicon); search_procedures \
and call_procedure for any other GIMP function; \
execute_python for anything else. Colors are hex only, like "#ff8800". In \
execute_python, wrap each change in image.undo_group_start() and \
image.undo_group_end(), then call Gimp.displays_flush(). Before a risky change call \
checkpoint; restore goes back to it."""

LITE_STEP_2 = """\
2. Make the change: create_canvas or open_image to start; draw_shape for rectangles, \
ellipses, lines, polygons and smooth curves through points, add_text for text (each on \
its own new layer, so one part can be fixed alone); select_region to pick an area, then \
fill to paint it; update_layer (name, opacity, visibility, blend mode, place, stack \
order) and delete_layer for layers; transform_layer to scale, rotate, flip or crop a \
layer; adjust_colors for brightness, contrast, hue, levels, curves and more; \
export_image when the user asks to save. Colors are hex only, like "#ff8800". Before a \
risky change call checkpoint; restore goes back to it."""


def instructions_text(max_rounds: int, profile: Profile) -> str:
    """The server instructions sent when an app connects.

    Step 2 names exactly the tools `profile` offers (a guard test checks both versions
    against the tools): a model told about a missing tool tries to call it.
    """
    make_the_change = LITE_STEP_2 if profile == LITE else FULL_STEP_2
    return f"""\
Drive a live GIMP 3.2 instance. Call ping_gimp first to check the connection.

Work in rounds whenever a request changes an image, at most {max_rounds} rounds:
1. Call get_image_state to see the open images and layer ids.
{make_the_change}
3. Look at the picture a changing tool sends back. For a bigger view or another \
image, call get_preview; judge the looks without the grid, and use grid=True only to \
check or fix positions (its numbers are image pixels). layer_id shows one layer alone, \
tiles=2 shows a texture's seams, compare="<checkpoint>" shows before and after.
4. Write PASS or FAIL with a short reason for each: {checks_text()}.
5. All PASS: stop. Otherwise fix only the FAIL items (step 2) and look again \
(step 3): that is the next round. After \
round {max_rounds}, stop even if something fails, and tell the user what is still wrong."""
