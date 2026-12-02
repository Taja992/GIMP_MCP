"""Image processing for what the model sees (Pillow). No MCP or GIMP code here."""

import io
from dataclasses import dataclass

from PIL import Image, ImageDraw

CHECKER_SQUARE = 8  # checkerboard square size, in preview pixels
CHECKER_LIGHT = (255, 255, 255)  # same look as GIMP's transparent canvas
CHECKER_DARK = (204, 204, 204)


@dataclass(frozen=True)  # frozen: read-only after creation, like a C# record
class Preview:
    """A finished preview: PNG bytes plus its size in pixels."""

    png: bytes
    width: int
    height: int


def make_preview(png: bytes, max_size: int) -> Preview:
    """Shrink a PNG so its longest side is at most `max_size`, showing transparency.

    Never enlarges a small image. Transparent areas are painted over a light
    checkerboard, because many vision models show transparent pixels as black.
    """
    with Image.open(io.BytesIO(png)) as opened:
        image = opened.convert("RGBA")  # one known format, whatever GIMP saved
    image.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)  # keeps the aspect ratio

    fully_opaque = image.getchannel("A").getextrema() == (255, 255)  # (lowest, highest) alpha
    if not fully_opaque:  # some pixels are (partly) transparent
        board = checkerboard(image.size)
        board.paste(image, mask=image)  # the alpha channel decides how much shows through
        image = board
    else:
        image = image.convert("RGB")  # no alpha needed: smaller file

    output = io.BytesIO()
    image.save(output, format="PNG")
    return Preview(png=output.getvalue(), width=image.width, height=image.height)


def checkerboard(size: tuple[int, int]) -> Image.Image:
    """A light grey checkerboard of the given size."""
    board = Image.new("RGB", size, CHECKER_LIGHT)
    draw = ImageDraw.Draw(board)
    width, height = size
    for top in range(0, height, CHECKER_SQUARE):
        for left in range(0, width, CHECKER_SQUARE):
            if (left // CHECKER_SQUARE + top // CHECKER_SQUARE) % 2:  # every other square
                right = left + CHECKER_SQUARE - 1
                bottom = top + CHECKER_SQUARE - 1
                draw.rectangle((left, top, right, bottom), fill=CHECKER_DARK)
    return board
