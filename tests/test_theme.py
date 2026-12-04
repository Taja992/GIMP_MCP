"""The page's look (gimp_viewer/theme.py): both palettes reach Streamlit, no purple anywhere."""

import colorsys
from dataclasses import asdict, fields

import streamlit.config

from gimp_viewer.theme import DARK, LIGHT, PALETTES, Palette, camel_case, theme_options

# Purple and violet hues on the color wheel, in degrees (blue ends near 250).
PURPLE_HUES = range(255, 330)


def hue_and_saturation(hex_color: str) -> tuple[float, float]:
    red, green, blue = (int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5))
    hue, _, saturation = colorsys.rgb_to_hls(red, green, blue)
    return hue * 360, saturation


def is_purple(hex_color: str) -> bool:
    hue, saturation = hue_and_saturation(hex_color)
    return saturation >= 0.1 and round(hue) in PURPLE_HUES


def test_the_theme_has_no_purple():
    """Guard: the owner asked for no purple anywhere in the page's colors."""
    for palette in (DARK, LIGHT):
        for name, color in asdict(palette).items():
            assert not is_purple(color), f"{name} = {color}"


def test_the_purple_guard_fires():
    assert is_purple("#7c3aed")  # a violet


def test_every_option_is_one_streamlit_knows():
    """Guard: a misspelled option would be ignored by Streamlit without a word."""
    streamlit.config.get_config_options()
    known = set(streamlit.config._config_options or {})  # private: Streamlit has no public list

    assert set(theme_options()) <= known


def test_each_palette_sets_every_color_of_its_theme():
    options = theme_options()

    for section, palette in PALETTES.items():
        for field in fields(Palette):
            assert options[f"theme.{section}.{camel_case(field.name)}"] == getattr(
                palette, field.name
            )


def test_names_become_streamlits_spelling():
    assert camel_case("secondary_background_color") == "secondaryBackgroundColor"
    assert camel_case("font") == "font"
