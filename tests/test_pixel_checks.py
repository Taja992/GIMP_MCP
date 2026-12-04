"""The deterministic picture checks, on small pictures drawn with Pillow.

Every check is tried on a right picture (passes) and a wrong one (fails): a check that
always passes would look fine on the right picture alone.
"""

from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from gimp_agent.pixel_checks import (
    COLOR_TOLERANCE,
    GRAY_TOLERANCE,
    Box,
    brighter_downward,
    canvas_size,
    centered,
    color_at,
    inside,
    inside_part,
    left_edge_at,
    load_picture,
    matches,
    no_color,
    on_top_of,
    same_shapes,
    transparent_at,
)

RED, WHITE, BLACK, YELLOW = "#ff0000", "#ffffff", "#000000", "#ffff00"


def canvas(
    width: int = 100, height: int = 100, color: str | tuple[int, ...] = WHITE
) -> Image.Image:
    """A plain RGBA picture."""
    return Image.new("RGBA", (width, height), color)


def with_box(picture: Image.Image, box: tuple[int, int, int, int], color: str) -> Image.Image:
    """The picture with a filled rectangle (Pillow boxes include their last pixel)."""
    ImageDraw.Draw(picture).rectangle(box, fill=color)
    return picture


def test_canvas_size():
    assert canvas_size(canvas(100, 50), 100, 50).passed
    outcome = canvas_size(canvas(100, 50), 50, 50)
    assert not outcome.passed
    assert outcome.reason == "the canvas is 100 x 50"


def test_color_at_allows_a_slightly_different_shade():
    shade = (255 - COLOR_TOLERANCE, 0, 0, 255)
    assert color_at(canvas(color=shade), (5, 5), RED).passed
    assert not color_at(canvas(color=(255 - COLOR_TOLERANCE - 1, 0, 0, 255)), (5, 5), RED).passed


def test_color_at_refuses_see_through_pixels_and_points_off_the_canvas():
    assert not color_at(canvas(color=(255, 0, 0, 0)), (5, 5), RED).passed  # red but invisible
    outcome = color_at(canvas(), (500, 5), WHITE)
    assert not outcome.passed
    assert "outside the canvas" in outcome.reason


def test_transparent_at():
    assert transparent_at(canvas(color=(0, 0, 0, 0)), (1, 1)).passed
    assert not transparent_at(canvas(), (1, 1)).passed


def test_centered_measures_the_colored_parts_box():
    assert centered(with_box(canvas(), (40, 40, 59, 59), RED), RED, within=2).passed
    outcome = centered(with_box(canvas(), (70, 70, 89, 89), RED), RED, within=2)
    assert not outcome.passed
    assert outcome.reason == "its center is at (80, 80), the canvas center at (50, 50)"


def test_a_missing_color_fails_and_says_so():
    outcome = centered(canvas(), RED, within=2)
    assert not outcome.passed
    assert outcome.reason == f"no {RED} pixels found"


def test_inside_a_region():
    top_left = Box(0, 0, 50, 50)
    assert inside(with_box(canvas(), (5, 5, 30, 30), RED), RED, top_left, "the top-left").passed
    assert not inside(with_box(canvas(), (5, 5, 60, 30), RED), RED, top_left, "the top-left").passed


def test_inside_part_like_eyes_in_a_face():
    face = with_box(canvas(), (20, 20, 79, 79), YELLOW)
    assert inside_part(with_box(face, (40, 40, 45, 45), BLACK), BLACK, YELLOW).passed
    face = with_box(canvas(), (20, 20, 79, 79), YELLOW)
    assert not inside_part(with_box(face, (40, 5, 45, 10), BLACK), BLACK, YELLOW).passed  # above


def test_on_top_of_like_a_roof_on_a_house():
    house = with_box(canvas(), (30, 50, 69, 89), BLACK)  # the body
    assert on_top_of(with_box(house, (30, 30, 69, 49), RED), RED, BLACK, within=2).passed
    house = with_box(canvas(), (30, 50, 69, 89), BLACK)
    floating = with_box(house, (30, 5, 69, 20), RED)  # 30 px above the body
    assert not on_top_of(floating, RED, BLACK, within=2).passed


def test_left_edge_at_finds_where_two_halves_meet():
    halves = with_box(canvas(), (50, 0, 99, 99), RED)
    assert left_edge_at(halves, RED, x=50, within=1).passed
    assert not left_edge_at(with_box(canvas(), (60, 0, 99, 99), RED), RED, x=50, within=1).passed


def test_no_color_accepts_gray_and_refuses_a_little_color():
    gray = with_box(canvas(color=(128, 128, 128, 255)), (10, 10, 20, 20), BLACK)
    assert no_color(gray).passed
    tinted = f"#8080{128 + GRAY_TOLERANCE + 1:02x}"  # gray with blue one level past the limit
    assert not no_color(with_box(gray, (30, 30, 31, 31), tinted)).passed


def test_matches_compares_size_and_pixels():
    picture = with_box(canvas(), (10, 10, 40, 40), RED)
    assert matches(picture, picture.copy(), "itself").passed
    assert not matches(picture, canvas(), "a white picture").passed
    assert not matches(picture, canvas(50, 50), "a smaller picture").passed


def test_same_shapes_ignores_the_exact_gray():
    shapes = with_box(canvas(color=BLACK), (10, 10, 40, 40), "#ffffff")
    lighter = with_box(canvas(color=BLACK), (10, 10, 40, 40), "#808080")
    moved = with_box(canvas(color=BLACK), (50, 10, 80, 40), "#ffffff")
    assert same_shapes(lighter, shapes, "the shapes").passed
    assert not same_shapes(moved, shapes, "the shapes").passed


def gradient(top: int, bottom: int) -> Image.Image:
    """A gray picture going from `top` to `bottom` brightness."""
    picture = canvas(10, 80)
    for y in range(80):
        level = round(top + (bottom - top) * y / 79)
        ImageDraw.Draw(picture).line((0, y, 9, y), fill=(level, level, level, 255))
    return picture


def test_brighter_downward():
    assert brighter_downward(gradient(20, 220)).passed
    assert not brighter_downward(gradient(220, 20)).passed  # upside down
    assert not brighter_downward(gradient(100, 110)).passed  # hardly changes


@pytest.mark.parametrize("mode", ["RGB", "P", "L"])
def test_load_picture_always_gives_rgba(tmp_path: Path, mode: str):
    path = tmp_path / "picture.png"
    Image.new(mode, (4, 4)).save(path)
    assert load_picture(path).mode == "RGBA"
