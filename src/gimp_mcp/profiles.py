"""Which tools each profile (GIMP_MCP_PROFILE, read in config.py) offers.

Every tool registers itself when its file is imported; server.main() then removes the
ones the profile leaves out, before the first client connects. Why a lite profile: a
client sends every tool's description to the model with each request. All tools cost
about 12,000 tokens, far more than a local model's usual 4,000-token context; these 16
cost about half. guidance.instructions_text() names the same tools (a guard test checks).
"""

from collections.abc import Iterable

from gimp_mcp.config import LITE, Profile

# Simple drawing, photo edits and basic logos. Left out: textures, palettes, more layer
# tools, filters, gradients and the code/procedure fallbacks (small models often write
# GIMP 2 code that fails). tests/test_profiles.py checks each name is a real tool.
LITE_TOOLS = frozenset(
    {
        # connect and look
        "ping_gimp",
        "get_image_state",
        "get_preview",
        # whole images
        "create_canvas",
        "open_image",
        "export_image",
        # draw
        "draw_shape",
        "fill",
        "add_text",
        "select_region",
        # layers and their look
        "update_layer",
        "delete_layer",
        "transform_layer",
        "adjust_colors",
        # go back
        "checkpoint",
        "restore",
    }
)


def tools_to_remove(profile: Profile, registered: Iterable[str]) -> list[str]:
    """The registered tools `profile` leaves out (none in the full profile), sorted."""
    if profile != LITE:
        return []
    return sorted(set(registered) - LITE_TOOLS)
