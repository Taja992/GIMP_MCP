"""The parts every tool shares (gimp_mcp/app.py). The lifespan and call_bridge are
exercised by every tool test; this file covers the small helpers."""

from gimp_mcp.app import given_args


def test_given_args_drops_only_what_was_left_out():
    args = given_args(x=0, name=None, overwrite=False, points=[], text="")

    # 0, False, [] and "" are real values the model gave; only None means "left out".
    assert args == {"x": 0, "overwrite": False, "points": [], "text": ""}
