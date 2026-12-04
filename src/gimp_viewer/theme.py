"""The page's look: a dark and a light palette, the fonts, as Streamlit theme options.

Streamlit draws every part itself (cards, badges, tables, metrics), so the whole look is
set through its theme settings, like a WPF ResourceDictionary: name a color once, every
control uses it. Both palettes are offered; Streamlit's menu (⋮ → Settings) switches
between them. Colors come from the owner's design (no purple, owner's choice).
"""

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Palette:
    """One theme's colors. Each field is a Streamlit option, in snake_case."""

    background_color: str
    secondary_background_color: str  # card headers, inputs, the run settings bar
    text_color: str
    primary_color: str  # the selected tab, links, focused inputs
    border_color: str  # card and table outlines
    code_background_color: str  # tool names and model names
    code_text_color: str  # Streamlit colors code green in dark unless told
    green_color: str  # PASS badges, passed checks
    orange_color: str  # a judge that was wrong, refused calls
    red_color: str  # FAIL badges, failed calls


DARK = Palette(
    background_color="#0b0f14",
    secondary_background_color="#131922",
    text_color="#e6edf3",
    primary_color="#22d3ee",  # cyan
    border_color="#2a3646",
    code_background_color="#19212c",
    code_text_color="#e6edf3",
    green_color="#34d399",
    orange_color="#f59e0b",
    red_color="#f87171",
)

LIGHT = Palette(
    background_color="#f7faf8",
    secondary_background_color="#ebefed",
    text_color="#181c1c",
    primary_color="#005c55",  # deep teal
    border_color="#bdc9c6",
    code_background_color="#e5e9e7",
    code_text_color="#181c1c",
    green_color="#047857",
    orange_color="#b45309",
    red_color="#ba1a1a",
)

PALETTES = {"dark": DARK, "light": LIGHT}

GOOGLE_FONTS = "https://fonts.googleapis.com/css2?family={family}&display=swap"

# Shared by both palettes. A Google Fonts link: the browser downloads the fonts when the
# page opens (offline, it falls back to the next font in the list).
SHARED = {
    "font": f"Geist:{GOOGLE_FONTS.format(family='Geist:wght@400;500;600')}, sans-serif",
    "headingFont": f"Outfit:{GOOGLE_FONTS.format(family='Outfit:wght@500;600;700')}, sans-serif",
    "codeFont": f"Geist Mono:{GOOGLE_FONTS.format(family='Geist+Mono:wght@400;500')}, monospace",
    "baseRadius": "8px",
    "showWidgetBorder": "true",
    "paddingTop": "2rem",  # Streamlit's default leaves a tall empty band under the tabs
    "headingFontSizes": '["2rem", "1.5rem", "1.25rem"]',  # h1-h3, smaller than the default
    "metricValueFontSize": "2rem",
}


def camel_case(name: str) -> str:
    """background_color -> backgroundColor (how Streamlit spells its options)."""
    first, *rest = name.split("_")
    return first + "".join(word.capitalize() for word in rest)


def theme_options() -> dict[str, str]:
    """Every theme setting by its full Streamlit name, e.g. "theme.dark.primaryColor"."""
    options = {f"theme.{name}": value for name, value in SHARED.items()}
    for section, palette in PALETTES.items():
        options |= {
            f"theme.{section}.{camel_case(name)}": color for name, color in asdict(palette).items()
        }
    return options
