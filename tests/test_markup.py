"""Streamlit Markdown pieces the pages share (gimp_viewer/markup.py)."""

from gimp_viewer.markup import Tone, badge, chip, plain


def test_a_badge_uses_its_tones_color():
    assert badge("PASS", Tone.GOOD) == ":green-badge[PASS]"
    assert badge("too kind", Tone.WARNING) == ":orange-badge[too kind]"


def test_badge_text_can_not_end_the_badge_early_or_format_itself():
    assert badge("a]b *c*", Tone.BAD) == r":red-badge[a\]b \*c\*]"
    assert plain("draw_shape") == r"draw\_shape"


def test_a_chip_is_code_and_drops_backticks():
    assert chip("draw_shape") == "`draw_shape`"
    assert chip("a`b") == "`ab`"
