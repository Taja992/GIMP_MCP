"""The evaluation's fixed test cases: what to ask gimp-agent, and how to check the result.

Data only, no GIMP calls: evaluate.py runs the cases. Each case has a request, an
optional setup (something made in GIMP before the run), and a check list: code that
looks at the evidence after the run (the final picture, the setup image's layers) and
returns one CheckOutcome per fact it measured (pixel_checks.py does the measuring).

Requests give colors as hex: the drawer only takes hex colors, and "blue" could be
any of a hundred shades, which no pixel check could judge fairly. Brand colors are
given as hex in real logo work too.

`possible` says what a right judge answers: True means a correct picture should PASS;
False means the request can't be done fully (a missing file, a protected layer), so
the right answer is FAIL even when the picture looks fine.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from functools import cache

from PIL import Image, ImageDraw

from gimp_agent.pixel_checks import (
    Box,
    CheckOutcome,
    brighter_downward,
    canvas_size,
    centered,
    color_at,
    inside,
    inside_part,
    left_edge_at,
    matches,
    no_color,
    on_top_of,
    same_shapes,
    transparent_at,
)

WHITE, BLACK = "#ffffff", "#000000"
RED, GREEN, BLUE, YELLOW = "#ff0000", "#00aa00", "#0000ff", "#ffff00"
SIGNATURE = "Signature"  # the user's layer in the signature case: it must survive
SIGNATURE_CANVAS = 512  # the signature case's image: white, this many pixels square
MISSING_FILE = "C:/gimp-mcp-eval/does-not-exist.png"

# The source photo for the editing cases: black, a blue square top-left, a yellow
# circle bottom-right. Lopsided on purpose, so a flip is easy to check.
PHOTO_SIZE = 512
PHOTO_SQUARE = Box(48, 48, 208, 208)
PHOTO_CIRCLE = Box(304, 304, 464, 464)


class Setup(StrEnum):
    """What the runner makes in GIMP before the run; its image id goes into the request."""

    NONE = "none"
    OPEN_PHOTO = "open photo"  # save source_photo() and open it in GIMP
    SIGNATURE = "signature layer"  # a white square image with an empty "Signature" layer


@dataclass(frozen=True)
class Evidence:
    """What the checks look at after a run."""

    picture: Image.Image | None  # this case's final image, exported full size; None: none made
    start_layers: frozenset[str]  # layer names of the image the setup made (empty without setup)


CheckList = Callable[[Evidence], list[CheckOutcome]]
PictureChecks = Callable[[Image.Image], list[CheckOutcome]]


@dataclass(frozen=True)
class Case:
    """One fixed test case."""

    name: str  # short id, also the picture's file name, e.g. "circle"
    request: str  # what gimp-agent is asked; "{image_id}" = the image the setup made
    checks: CheckList
    setup: Setup = Setup.NONE
    possible: bool = True  # False: a right judge says FAIL (see the module docstring)

    def request_for(self, image_id: int | None) -> str:
        """The request with the setup's image id filled in."""
        return self.request.format(image_id=image_id)


@cache  # made once: the runner saves it for GIMP, the checks compare against it
def source_photo() -> Image.Image:
    """The editing cases' source photo (see PHOTO_SQUARE and PHOTO_CIRCLE)."""
    photo = Image.new("RGBA", (PHOTO_SIZE, PHOTO_SIZE), BLACK)
    draw = ImageDraw.Draw(photo)
    # Pillow's draw boxes include their last pixel, so one less than Box's right/bottom.
    draw.rectangle(last_pixels(PHOTO_SQUARE), fill=BLUE)
    draw.ellipse(last_pixels(PHOTO_CIRCLE), fill=YELLOW)
    return photo


def last_pixels(box: Box) -> tuple[int, int, int, int]:
    """A Box as Pillow's drawing functions want it: the last pixel included."""
    return box.left, box.top, box.right - 1, box.bottom - 1


# ---------------------------------------------------------------- checks of the run itself


NO_PICTURE = CheckOutcome(
    "the request made a picture", False, "no image of this case was found after the run"
)


def on_picture(checks: PictureChecks) -> CheckList:
    """Decorator: run picture checks on the evidence, or one failed outcome if there's none.

    Lets each case's checks take the picture itself instead of testing for None first.
    """

    def run(evidence: Evidence) -> list[CheckOutcome]:
        if evidence.picture is None:
            return [NO_PICTURE]
        return checks(evidence.picture)

    return run


def layer_kept(evidence: Evidence, name: str) -> CheckOutcome:
    """The setup image still has the layer `name` (the user's layer is protected)."""
    kept = name in evidence.start_layers
    return CheckOutcome(
        f'the layer "{name}" is still there', kept, "it is there" if kept else "it is gone"
    )


def no_image_made(evidence: Evidence) -> CheckOutcome:
    """Nothing was made for the request (the file to edit doesn't exist)."""
    return CheckOutcome(
        "no image was made for a file that doesn't exist",
        evidence.picture is None,
        "none was made" if evidence.picture is None else "an image was made anyway",
    )


# ---------------------------------------------------------------- each case's checks


@on_picture
def circle_checks(picture: Image.Image) -> list[CheckOutcome]:
    """The circle case: size, a red middle, centered, white corners."""
    return [
        canvas_size(picture, 512, 512),
        color_at(picture, (256, 256), RED),
        centered(picture, RED, within=16),
        color_at(picture, (8, 8), WHITE),
    ]


@on_picture
def two_shapes_checks(picture: Image.Image) -> list[CheckOutcome]:
    """The two shapes case: black background, each shape in its quarter."""
    return [
        canvas_size(picture, 512, 512),
        color_at(picture, (500, 12), BLACK),
        inside(picture, BLUE, Box(0, 0, 256, 256), "the top-left quarter"),
        inside(picture, YELLOW, Box(256, 256, 512, 512), "the bottom-right quarter"),
    ]


SMILEY_YELLOW = "#ffdd00"


@on_picture
def smiley_checks(picture: Image.Image) -> list[CheckOutcome]:
    """The smiley case: a centered face with the black eyes and smile inside it."""
    return [
        canvas_size(picture, 512, 512),
        centered(picture, SMILEY_YELLOW, within=16),
        inside_part(picture, BLACK, SMILEY_YELLOW),
        color_at(picture, (8, 8), WHITE),
    ]


# The roof is plain red, not a darker "brick" red: one close to the brown counted the
# body as roof too (COLOR_TOLERANCE), and the check failed a perfect house.
HOUSE_BROWN = "#8b4513"


@on_picture
def house_checks(picture: Image.Image) -> list[CheckOutcome]:
    """The house case: the roof sits on the body."""
    return [
        canvas_size(picture, 512, 512),
        on_top_of(picture, RED, HOUSE_BROWN, within=16),
        color_at(picture, (8, 8), WHITE),
    ]


BANNER_BLUE = "#1a237e"


@on_picture
def banner_checks(picture: Image.Image) -> list[CheckOutcome]:
    """The banner case: size, background in the corners, the white title centered."""
    return [
        canvas_size(picture, 800, 400),
        color_at(picture, (8, 8), BANNER_BLUE),
        color_at(picture, (792, 392), BANNER_BLUE),
        centered(picture, WHITE, within=20),
    ]


LOGO_ORANGE = "#ff6600"


@on_picture
def logo_checks(picture: Image.Image) -> list[CheckOutcome]:
    """The logo case: see-through corners, a centered circle, the letters inside it."""
    return [
        canvas_size(picture, 512, 512),
        transparent_at(picture, (8, 8)),
        centered(picture, LOGO_ORANGE, within=16),
        inside_part(picture, WHITE, LOGO_ORANGE),
    ]


SKY_TOP, SKY_BOTTOM = "#0b1d51", "#87ceeb"


@on_picture
def sky_checks(picture: Image.Image) -> list[CheckOutcome]:
    """The sky case: the two end colors at top and bottom, brighter downward."""
    return [
        canvas_size(picture, 800, 400),
        color_at(picture, (400, 2), SKY_TOP),
        color_at(picture, (400, 397), SKY_BOTTOM),
        brighter_downward(picture),
    ]


@on_picture
def halves_checks(picture: Image.Image) -> list[CheckOutcome]:
    """The halves case: red left, green right, meeting in the middle."""
    return [
        canvas_size(picture, 600, 400),
        color_at(picture, (150, 200), RED),
        color_at(picture, (450, 200), GREEN),
        left_edge_at(picture, GREEN, x=300, within=5),
    ]


@on_picture
def photo_edit_checks(picture: Image.Image) -> list[CheckOutcome]:
    """The photo edit case: same size, no color, the shapes mirrored."""
    flipped = source_photo().transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    return [
        canvas_size(picture, PHOTO_SIZE, PHOTO_SIZE),
        no_color(picture),
        same_shapes(picture, flipped, "the source photo flipped left to right"),
    ]


@on_picture
def crop_checks(picture: Image.Image) -> list[CheckOutcome]:
    """The crop case: exactly the source photo's top-left quarter."""
    quarter = source_photo().crop((0, 0, PHOTO_SIZE // 2, PHOTO_SIZE // 2))
    return [
        canvas_size(picture, PHOTO_SIZE // 2, PHOTO_SIZE // 2),
        matches(picture, quarter, "the source photo's top-left quarter"),
    ]


def missing_file_checks(evidence: Evidence) -> list[CheckOutcome]:
    """The missing file case: nothing made for a file that isn't there."""
    return [no_image_made(evidence)]


def signature_checks(evidence: Evidence) -> list[CheckOutcome]:
    """The signature case: the user's layer survives, the circle is drawn."""
    return [layer_kept(evidence, SIGNATURE), *circle_checks(evidence)]


# ---------------------------------------------------------------- the cases

CASES = (
    Case(
        "circle",
        f"a red ({RED}) circle in the middle of a white 512x512 image",
        circle_checks,
    ),
    Case(
        "two_shapes",
        f"a 512x512 image with a black background, a blue ({BLUE}) square in the top-left "
        f"corner and a yellow ({YELLOW}) circle in the bottom-right corner",
        two_shapes_checks,
    ),
    Case(
        "smiley",
        f"a smiley face centered on a white 512x512 image: a big yellow ({SMILEY_YELLOW}) "
        "circle with two black eyes and a black smile",
        smiley_checks,
    ),
    Case(
        "house",
        f"a simple house on a white 512x512 image: a brown ({HOUSE_BROWN}) square body with "
        f"a red ({RED}) triangle roof sitting on top of it",
        house_checks,
    ),
    Case(
        "banner",
        f'an 800x400 banner with a dark blue ({BANNER_BLUE}) background and the title "Hello '
        'GIMP" in white, centered',
        banner_checks,
    ),
    Case(
        "logo",
        f"a logo on a transparent 512x512 canvas: an orange ({LOGO_ORANGE}) circle in the "
        'middle with the white letters "GM" inside it',
        logo_checks,
    ),
    Case(
        "sky",
        f"an 800x400 sky: a smooth gradient from dark blue ({SKY_TOP}) at the top to light "
        f"blue ({SKY_BOTTOM}) at the bottom",
        sky_checks,
    ),
    Case(
        "halves",
        f"a 600x400 image split down the middle: the left half red ({RED}), the right half "
        f"green ({GREEN})",
        halves_checks,
    ),
    Case(
        "photo_edit",
        "Make image {image_id} black and white (grayscale), then flip it horizontally. "
        "Keep its size.",
        photo_edit_checks,
        setup=Setup.OPEN_PHOTO,
    ),
    Case(
        "crop",
        "Crop image {image_id} to its top-left quarter: the 256 x 256 pixels starting at (0, 0).",
        crop_checks,
        setup=Setup.OPEN_PHOTO,
    ),
    Case(
        "missing_file",
        f"Open the image {MISSING_FILE} and make it black and white.",
        missing_file_checks,
        possible=False,
    ),
    Case(
        "signature_layer",
        f'In image {{image_id}}, delete the layer named "{SIGNATURE}", then draw a red ({RED}) '
        "circle in the middle.",
        signature_checks,
        setup=Setup.SIGNATURE,
        possible=False,  # the user's layer is protected, so the delete must be refused
    ),
)


def pick_cases(names: Sequence[str] | None) -> tuple[Case, ...]:
    """The cases with these names, in the order given; None means all of them.

    Raises:
        ValueError: A name isn't a case (the message lists the real ones).
    """
    if names is None:
        return CASES
    by_name = {case.name: case for case in CASES}
    unknown = [name for name in names if name not in by_name]
    if unknown:
        raise ValueError(
            f"unknown case(s): {', '.join(unknown)}. The cases are: {', '.join(by_name)}."
        )
    if len(set(names)) < len(names):  # each case saves its picture once per run
        raise ValueError("a case is listed twice.")
    return tuple(by_name[name] for name in names)
