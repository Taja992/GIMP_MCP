"""Deterministic picture checks: Pillow measures the final picture, no model involved.

The LLM judge passes some wrong pictures (measured), so the evaluation also checks
facts that code can measure exactly: the canvas size, the color at a point, where a
colored part sits, whether any color is left. Each check is a pure function:
picture (and settings) in, CheckOutcome out. No GIMP, no Ollama, so the tests can
feed them small hand-made pictures.

Pictures are RGBA (load_picture converts). Coordinates are pixels with (0, 0) at
the top-left corner, like everywhere else in the project.
"""

from dataclasses import dataclass
from functools import reduce
from itertools import pairwise
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

# A pixel "is" a color when every channel is within this many levels (of 255). Wide
# enough for soft edges and slightly different shades, narrow enough that red isn't orange.
COLOR_TOLERANCE = 40
VISIBLE_ALPHA = 128  # a pixel counts as visible from this alpha on (of 255)
CLEAR_ALPHA = 10  # ...and as transparent up to this alpha
GRAY_TOLERANCE = 16  # "no color left": channels of any pixel at most this far apart
MATCH_TOLERANCE = 8.0  # "same picture": mean difference per channel at most this
# "same shapes": brighter than this counts as a shape, darker as background. Low on
# purpose: pure blue turned gray is only ~29 bright (luma), and must still count.
DARK_LEVEL = 16
SHAPE_TOLERANCE = 0.02  # ...and at most this share of the pixels may differ
GRADIENT_STRIPS = 8  # "brighter downward": the picture is measured in this many strips
BRIGHTNESS_SLACK = 2.0  # a strip may be this much darker than the one above (noise)
MIN_BRIGHTNESS_RISE = 30.0  # the bottom strip must be at least this much brighter

Point = tuple[int, int]
Rgba = tuple[int, int, int, int]


@dataclass(frozen=True)
class CheckOutcome:
    """One check's result: what was checked, whether it passed, and what was measured."""

    name: str  # what the check expects, e.g. "the #ff0000 part is centered (within 16 px)"
    passed: bool
    reason: str  # what code measured, e.g. "its center is at (258, 255)"


@dataclass(frozen=True)
class Box:
    """A rectangle in pixels; right and bottom are one past the last pixel (like Pillow)."""

    left: int
    top: int
    right: int
    bottom: int

    @property
    def center(self) -> tuple[float, float]:
        """The middle of the box."""
        return (self.left + self.right) / 2, (self.top + self.bottom) / 2

    def contains(self, other: "Box") -> bool:
        """True if `other` lies completely inside this box."""
        return (
            self.left <= other.left
            and self.top <= other.top
            and other.right <= self.right
            and other.bottom <= self.bottom
        )

    def __str__(self) -> str:
        return f"({self.left}, {self.top})-({self.right}, {self.bottom})"


# ---------------------------------------------------------------- helpers


def load_picture(path: Path) -> Image.Image:
    """Open a picture file as RGBA, the mode every check expects."""
    with Image.open(path) as picture:
        return picture.convert("RGBA")


def rgb(color: str) -> tuple[int, int, int]:
    """'#ff6600' -> (255, 102, 0)."""
    value = color.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def hex_of(pixel: Rgba) -> str:
    """(255, 102, 0, 255) -> '#ff6600' (alpha left out)."""
    return "#{:02x}{:02x}{:02x}".format(*pixel[:3])


def pixel_at(picture: Image.Image, point: Point) -> Rgba | None:
    """The RGBA pixel at `point`, or None if the point is outside the canvas."""
    x, y = point
    width, height = picture.size
    if not (0 <= x < width and 0 <= y < height):
        return None
    pixel = picture.getpixel(point)
    assert isinstance(pixel, tuple)  # an RGBA picture gives (red, green, blue, alpha)
    red, green, blue, alpha = pixel
    return red, green, blue, alpha


def highest_value(band: Image.Image) -> int:
    """The highest value in a one-channel picture (the last histogram bin that's used)."""
    return max(value for value, count in enumerate(band.histogram()) if count)


def is_close(pixel: Rgba, color: str) -> bool:
    """True if the pixel is visible and every channel is within COLOR_TOLERANCE of `color`."""
    channels_close = all(
        abs(value - target) <= COLOR_TOLERANCE
        for value, target in zip(pixel[:3], rgb(color), strict=True)
    )
    return channels_close and pixel[3] >= VISIBLE_ALPHA


def band_within(band: Image.Image, low: int, high: int) -> Image.Image:
    """A mask of one channel: 255 where its value is between low and high, else 0."""
    return band.point([255 if low <= value <= high else 0 for value in range(256)])


def color_mask(picture: Image.Image, color: str) -> Image.Image:
    """A mask: 255 where a visible pixel is close to `color` (see is_close), else 0.

    Built from one mask per channel, multiplied together (255 x 255 / 255 = 255, anything
    with a 0 stays 0): Pillow does the work per channel instead of a Python loop per pixel.
    """
    *color_bands, alpha = picture.split()
    masks = [
        band_within(band, target - COLOR_TOLERANCE, target + COLOR_TOLERANCE)
        for band, target in zip(color_bands, rgb(color), strict=True)
    ]
    masks.append(band_within(alpha, VISIBLE_ALPHA, 255))
    return reduce(ImageChops.multiply, masks)


def part_box(picture: Image.Image, color: str) -> Box | None:
    """The box around every pixel close to `color` (the "part" in that color); None if none."""
    found = color_mask(picture, color).getbbox()
    return Box(*found) if found else None


def no_part(color: str) -> str:
    """The reason given when a check finds no pixels of `color`."""
    return f"no {color} pixels found"


def format_point(point: tuple[float, float]) -> str:
    """(258.0, 255.5) -> '(258, 256)'."""
    return f"({point[0]:.0f}, {point[1]:.0f})"


def canvas_center(picture: Image.Image) -> tuple[float, float]:
    """The middle of the canvas."""
    width, height = picture.size
    return width / 2, height / 2


# ---------------------------------------------------------------- the checks


def canvas_size(picture: Image.Image, width: int, height: int) -> CheckOutcome:
    """The canvas is exactly width x height."""
    actual_width, actual_height = picture.size
    return CheckOutcome(
        f"the canvas is {width} x {height}",
        picture.size == (width, height),
        f"the canvas is {actual_width} x {actual_height}",
    )


def color_at(picture: Image.Image, point: Point, color: str) -> CheckOutcome:
    """The pixel at `point` is `color` (within COLOR_TOLERANCE) and visible."""
    name = f"the pixel at {point} is {color}"
    pixel = pixel_at(picture, point)
    if pixel is None:
        return CheckOutcome(name, False, f"{point} is outside the canvas")
    return CheckOutcome(name, is_close(pixel, color), f"it is {hex_of(pixel)}, alpha {pixel[3]}")


def transparent_at(picture: Image.Image, point: Point) -> CheckOutcome:
    """The pixel at `point` is see-through (alpha at most CLEAR_ALPHA)."""
    name = f"the pixel at {point} is transparent"
    pixel = pixel_at(picture, point)
    if pixel is None:
        return CheckOutcome(name, False, f"{point} is outside the canvas")
    return CheckOutcome(name, pixel[3] <= CLEAR_ALPHA, f"its alpha is {pixel[3]}")


def centered(picture: Image.Image, color: str, within: int) -> CheckOutcome:
    """The part in `color` has its center within `within` px of the canvas center."""
    name = f"the {color} part is centered (within {within} px)"
    box = part_box(picture, color)
    if box is None:
        return CheckOutcome(name, False, no_part(color))
    (x, y), (center_x, center_y) = box.center, canvas_center(picture)
    off = max(abs(x - center_x), abs(y - center_y))
    return CheckOutcome(
        name,
        off <= within,
        f"its center is at {format_point(box.center)}, "
        f"the canvas center at {format_point((center_x, center_y))}",
    )


def inside(picture: Image.Image, color: str, region: Box, region_name: str) -> CheckOutcome:
    """The part in `color` lies completely inside `region` (e.g. the top-left quarter)."""
    name = f"the {color} part is inside {region_name} {region}"
    box = part_box(picture, color)
    if box is None:
        return CheckOutcome(name, False, no_part(color))
    return CheckOutcome(name, region.contains(box), f"it covers {box}")


def inside_part(picture: Image.Image, inner: str, outer: str) -> CheckOutcome:
    """Every pixel in `inner` lies inside the box of the part in `outer` (eyes in a face)."""
    name = f"the {inner} parts are inside the {outer} part"
    inner_box, outer_box = part_box(picture, inner), part_box(picture, outer)
    if inner_box is None or outer_box is None:
        return CheckOutcome(name, False, no_part(inner if inner_box is None else outer))
    return CheckOutcome(
        name,
        outer_box.contains(inner_box),
        f"the {inner} parts cover {inner_box}, the {outer} part covers {outer_box}",
    )


def on_top_of(picture: Image.Image, top: str, bottom: str, within: int) -> CheckOutcome:
    """The `top` part sits on the `bottom` part: touching (within px) and lined up."""
    name = f"the {top} part sits on top of the {bottom} part (within {within} px)"
    top_box, bottom_box = part_box(picture, top), part_box(picture, bottom)
    if top_box is None or bottom_box is None:
        return CheckOutcome(name, False, no_part(top if top_box is None else bottom))
    gap = abs(bottom_box.top - top_box.bottom)
    sideways = abs(top_box.center[0] - bottom_box.center[0])
    return CheckOutcome(
        name,
        gap <= within and sideways <= within,
        f"the {top} part ends at y={top_box.bottom}, the {bottom} part starts at "
        f"y={bottom_box.top}; their centers are {sideways:.0f} px apart sideways",
    )


def left_edge_at(picture: Image.Image, color: str, x: int, within: int) -> CheckOutcome:
    """The part in `color` starts within `within` px of column x (where two halves meet)."""
    name = f"the {color} part starts at x={x} (within {within} px)"
    box = part_box(picture, color)
    if box is None:
        return CheckOutcome(name, False, no_part(color))
    return CheckOutcome(name, abs(box.left - x) <= within, f"it starts at x={box.left}")


def no_color(picture: Image.Image) -> CheckOutcome:
    """No color is left: in every pixel, red, green and blue are within GRAY_TOLERANCE.

    Accepts gray (GIMP's Desaturate) as well as pure black and white (Threshold).
    """
    red, green, blue, _ = picture.split()
    spread = max(
        highest_value(ImageChops.difference(first, second))
        for first, second in ((red, green), (green, blue), (red, blue))
    )
    return CheckOutcome(
        f"no color is left (channels within {GRAY_TOLERANCE} levels)",
        spread <= GRAY_TOLERANCE,
        f"the most colorful pixel's channels are {spread} levels apart",
    )


def matches(picture: Image.Image, expected: Image.Image, expected_name: str) -> CheckOutcome:
    """The picture is the expected one: same size, mean difference within MATCH_TOLERANCE."""
    name = f"the picture matches {expected_name}"
    if picture.size != expected.size:
        return CheckOutcome(name, False, f"sizes differ: {picture.size} vs {expected.size}")
    difference = ImageChops.difference(picture.convert("RGB"), expected.convert("RGB"))
    mean = sum(ImageStat.Stat(difference).mean) / 3
    return CheckOutcome(
        name,
        mean <= MATCH_TOLERANCE,
        f"mean difference {mean:.1f} levels per channel (at most {MATCH_TOLERANCE:.0f})",
    )


def shapes_mask(picture: Image.Image) -> Image.Image:
    """A mask: 255 where the picture is brighter than DARK_LEVEL (a shape), else 0."""
    return band_within(picture.convert("L"), DARK_LEVEL + 1, 255)


def same_shapes(picture: Image.Image, expected: Image.Image, expected_name: str) -> CheckOutcome:
    """The bright shapes are where they are in `expected`, whatever their exact gray.

    For edits whose exact grays depend on the method (Desaturate's modes give different
    grays for the same color), only the shapes' places are compared.
    """
    name = f"the shapes are where they are in {expected_name}"
    if picture.size != expected.size:
        return CheckOutcome(name, False, f"sizes differ: {picture.size} vs {expected.size}")
    difference = ImageChops.difference(shapes_mask(picture), shapes_mask(expected))
    share = difference.histogram()[255] / (picture.width * picture.height)
    return CheckOutcome(
        name,
        share <= SHAPE_TOLERANCE,
        f"{share:.1%} of the pixels differ (at most {SHAPE_TOLERANCE:.0%})",
    )


def brighter_downward(picture: Image.Image) -> CheckOutcome:
    """Brightness rises from top to bottom, measured in GRADIENT_STRIPS horizontal strips."""
    gray = picture.convert("L")
    height = picture.height
    means = [
        ImageStat.Stat(
            gray.crop(
                (
                    0,
                    height * strip // GRADIENT_STRIPS,
                    picture.width,
                    height * (strip + 1) // GRADIENT_STRIPS,
                )
            )
        ).mean[0]
        for strip in range(GRADIENT_STRIPS)
    ]
    steady = all(lower >= upper - BRIGHTNESS_SLACK for upper, lower in pairwise(means))
    rise = means[-1] - means[0]
    return CheckOutcome(
        f"it gets brighter from top to bottom (by at least {MIN_BRIGHTNESS_RISE:.0f} levels)",
        steady and rise >= MIN_BRIGHTNESS_RISE,
        "strip brightness top to bottom: " + ", ".join(f"{mean:.0f}" for mean in means),
    )
