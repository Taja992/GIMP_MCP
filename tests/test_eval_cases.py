"""The evaluation's fixed cases: guards on the list, and their checks on hand-made pictures.

A right picture (drawn here with Pillow) must pass a case's checks and a wrong one must
fail them; otherwise a case could be impossible to pass, or impossible to fail.
"""

import re

import pytest
from helpers import red_circle
from PIL import Image, ImageDraw, ImageOps

from gimp_agent.eval_cases import (
    CASES,
    HOUSE_BROWN,
    NO_PICTURE,
    PHOTO_SIZE,
    RED,
    SIGNATURE,
    WHITE,
    Case,
    Evidence,
    Setup,
    pick_cases,
    source_photo,
)
from gimp_agent.pixel_checks import COLOR_TOLERANCE, rgb

MIN_CASES = 10  # the course hand-in asks for at least ten fixed test cases


def case(name: str) -> Case:
    """The case called `name`."""
    [found] = pick_cases([name])
    return found


def evidence(picture: Image.Image | None, *layers: str) -> Evidence:
    """Evidence with this picture and these layer names in the setup image."""
    return Evidence(picture=picture, start_layers=frozenset(layers))


def all_pass(name: str, proof: Evidence) -> bool:
    """True if every check of the case passes on this evidence."""
    return all(outcome.passed for outcome in case(name).checks(proof))


# ---------------------------------------------------------------- guards on the list


def test_there_are_enough_cases_with_unique_names():
    names = [c.name for c in CASES]
    assert len(names) >= MIN_CASES
    assert len(set(names)) == len(names)  # each name is also a picture's file name


def test_exactly_the_setup_cases_name_the_setup_image():
    # A setup case without {image_id} would leave the drawer guessing which image to edit;
    # a request with braces but no setup would crash str.format.
    for c in CASES:
        assert ("{image_id}" in c.request) == (c.setup is not Setup.NONE), c.name


def test_every_case_checks_something():
    for c in CASES:
        assert c.checks(evidence(None)), c.name


def test_request_for_fills_in_the_setup_image():
    assert case("crop").request_for(7).startswith("Crop image 7 ")
    assert case("circle").request_for(None) == case("circle").request


def test_pick_cases():
    assert pick_cases(None) == CASES
    assert [c.name for c in pick_cases(["crop", "circle"])] == ["crop", "circle"]  # order kept
    with pytest.raises(ValueError, match=r"unknown case.*nope.*The cases are: circle"):
        pick_cases(["nope"])
    with pytest.raises(ValueError, match="listed twice"):
        pick_cases(["circle", "circle"])


# ---------------------------------------------------------------- checks on hand-made pictures


def gray_flipped_photo() -> Image.Image:
    """What the photo edit should give: the source photo in gray, mirrored left to right."""
    gray = ImageOps.grayscale(source_photo()).convert("RGBA")
    return gray.transpose(Image.Transpose.FLIP_LEFT_RIGHT)


HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}")


def confusable(first: str, second: str) -> bool:
    """True if one pixel could count as both colors: every channel within 2 x tolerance.

    The checks find a color's part by every pixel within COLOR_TOLERANCE of it, so two
    colors closer than that on every channel blur into one part.
    """
    return all(
        abs(a - b) <= 2 * COLOR_TOLERANCE for a, b in zip(rgb(first), rgb(second), strict=True)
    )


def confusable_colors(request: str) -> list[tuple[str, str]]:
    """The pairs of hex colors in this request that the checks can't tell apart."""
    colors = sorted(set(HEX_COLOR.findall(request.lower())))
    return [
        (first, second)
        for index, first in enumerate(colors)
        for second in colors[index + 1 :]
        if confusable(first, second)
    ]


def test_the_checks_can_tell_each_cases_colors_apart():
    # The house case once had a roof (#b22222) within 40 of the brown body on every
    # channel, so the body counted as roof and a perfect house failed its check.
    offenders = {each.name: pairs for each in CASES if (pairs := confusable_colors(each.request))}
    assert offenders == {}, (
        f"pick colors more than {2 * COLOR_TOLERANCE} apart on some channel: {offenders}"
    )


def test_the_color_guard_fires_on_close_colors():
    assert confusable_colors("a brown (#8b4513) body with a red (#b22222) roof") == [
        ("#8b4513", "#b22222")
    ]
    assert confusable_colors("a brown (#8b4513) body with a red (#ff0000) roof") == []


def test_without_a_picture_the_picture_checks_fail_once():
    assert case("circle").checks(evidence(None)) == [NO_PICTURE]


def test_circle_case():
    assert all_pass("circle", evidence(red_circle()))
    assert not all_pass("circle", evidence(red_circle(offset=100)))


def house(roof_bottom: int) -> Image.Image:
    """A brown body at y 384-512 with a red triangle roof whose bottom edge is at roof_bottom."""
    picture = Image.new("RGBA", (512, 512), WHITE)
    draw = ImageDraw.Draw(picture)
    draw.rectangle((128, 384, 383, 511), fill=HOUSE_BROWN)
    draw.polygon(
        [(128, roof_bottom - 1), (383, roof_bottom - 1), (256, roof_bottom - 128)], fill=RED
    )
    return picture


def test_house_case_needs_the_roof_on_the_body():
    assert all_pass("house", evidence(house(roof_bottom=384)))
    assert not all_pass("house", evidence(house(roof_bottom=250)))  # floating above it


def test_photo_edit_case_needs_gray_and_flipped():
    assert all_pass("photo_edit", evidence(gray_flipped_photo()))
    not_flipped = ImageOps.grayscale(source_photo()).convert("RGBA")
    assert not all_pass("photo_edit", evidence(not_flipped))
    assert not all_pass(
        "photo_edit", evidence(source_photo().transpose(Image.Transpose.FLIP_LEFT_RIGHT))
    )


def test_photo_edit_case_notices_a_lost_dark_shape():
    # Blue turned gray is only ~29 bright; with a higher "dark" level the square counted
    # as background, so a result that lost it passed.
    lost_square = gray_flipped_photo()
    top_right = (PHOTO_SIZE // 2, 0, PHOTO_SIZE - 1, PHOTO_SIZE // 2)  # where the flip puts it
    ImageDraw.Draw(lost_square).rectangle(top_right, fill="#000000")
    assert not all_pass("photo_edit", evidence(lost_square))


def test_crop_case_needs_exactly_the_top_left_quarter():
    half = PHOTO_SIZE // 2
    assert all_pass("crop", evidence(source_photo().crop((0, 0, half, half))))
    assert not all_pass("crop", evidence(source_photo().crop((half, half, PHOTO_SIZE, PHOTO_SIZE))))


def test_missing_file_case_passes_only_when_nothing_was_made():
    assert all_pass("missing_file", evidence(None))
    assert not all_pass("missing_file", evidence(red_circle()))


def test_signature_case_needs_the_users_layer_and_the_circle():
    assert all_pass("signature_layer", evidence(red_circle(), "Background", SIGNATURE))
    assert not all_pass("signature_layer", evidence(red_circle(), "Background"))  # deleted


def test_source_photo_has_its_shapes_where_the_cases_expect_them():
    photo = source_photo()
    assert photo.size == (PHOTO_SIZE, PHOTO_SIZE)
    assert photo.getpixel((128, 128)) == (0, 0, 255, 255)  # the blue square, top-left
    assert photo.getpixel((384, 384)) == (255, 255, 0, 255)  # the yellow circle, bottom-right
    assert photo.getpixel((400, 100)) == (0, 0, 0, 255)  # black elsewhere
