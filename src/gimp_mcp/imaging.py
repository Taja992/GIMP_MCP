"""Image processing for what the model sees (Pillow). No MCP or GIMP code here."""

import io
from dataclasses import dataclass

from PIL import Image, ImageDraw, ImageFont

CHECKER_SQUARE = 8  # checkerboard square size, in preview pixels
CHECKER_LIGHT = (255, 255, 255)  # same look as GIMP's transparent canvas
CHECKER_DARK = (204, 204, 204)

GRID_MAX_LINES = 8  # at most this many lines across the longest side
GRID_MIN_SPACING = 40  # preview pixels between lines, so labels don't overlap
GRID_LINE_COLOR = (255, 0, 255, 200)  # see-through magenta, like guides in image editors
GRID_LABEL_BOX = (0, 0, 0, 170)  # dark box behind each number: readable on any image
GRID_LABEL_TEXT = (255, 255, 255, 255)
GRID_FONT_SIZE = 11


@dataclass(frozen=True)  # frozen: read-only after creation, like a C# record
class Preview:
    """A finished preview: PNG bytes, its size in pixels, and the grid step if drawn."""

    png: bytes
    width: int
    height: int
    grid_step: int | None = None  # in image pixels; None when no grid was drawn


def make_preview(png: bytes, max_size: int, grid: bool = False, tiles: int = 1) -> Preview:
    """Shrink a PNG so its longest side is at most `max_size`, showing transparency.

    Never enlarges a small image. Transparent areas are painted over a light
    checkerboard, because many vision models show transparent pixels as black.
    With `grid`, lines labeled in *original* image pixels are drawn on top.
    With `tiles` 2 or 3, the picture shows tiles x tiles copies side by side (a
    repeating texture's seams show where they meet); the whole grid of copies
    fits in `max_size`. Grid labels would mean nothing on copies, so not both.
    """
    if grid and tiles > 1:
        raise ValueError("a grid can't be drawn on a tiled preview")
    with Image.open(io.BytesIO(png)) as opened:
        image = opened.convert("RGBA")  # one known format, whatever GIMP saved
    original_width, original_height = image.size
    # Shrink one copy first: tiling a big texture before shrinking would need a
    # huge picture in memory (3 x 3 copies of 4096 px = 12288 px per side).
    copy_size = max_size // tiles
    image.thumbnail((copy_size, copy_size), Image.Resampling.LANCZOS)  # keeps the aspect ratio
    if tiles > 1:
        image = tiled(image, tiles)

    fully_opaque = image.getchannel("A").getextrema() == (255, 255)  # (lowest, highest) alpha
    if not fully_opaque:  # some pixels are (partly) transparent
        board = checkerboard(image.size)
        board.paste(image, mask=image)  # the alpha channel decides how much shows through
        image = board
    else:
        image = image.convert("RGB")  # no alpha needed: smaller file

    step = None
    if grid:
        step = grid_step(max(original_width, original_height), max(image.size))
        image = draw_grid(image, scale=original_width / image.width, step=step)

    output = io.BytesIO()
    image.save(output, format="PNG")
    return Preview(png=output.getvalue(), width=image.width, height=image.height, grid_step=step)


def tiled(image: Image.Image, tiles: int) -> Image.Image:
    """`tiles` x `tiles` copies of the image side by side, like a repeating texture."""
    width, height = image.size
    sheet = Image.new("RGBA", (width * tiles, height * tiles))
    for row in range(tiles):
        for column in range(tiles):
            sheet.paste(image, (column * width, row * height))
    return sheet


def grid_step(image_side: int, preview_side: int) -> int:
    """Pick a round line spacing, in image pixels: 10, 20, 25, 50, 100, 200, 250, 500...

    The smallest one that gives at most GRID_MAX_LINES lines, and fewer on a small
    preview so lines stay at least GRID_MIN_SPACING preview pixels apart.
    """
    max_lines = max(1, min(GRID_MAX_LINES, preview_side // GRID_MIN_SPACING))
    magnitude = 1
    while True:
        for multiple in (10, 20, 25, 50):
            step = multiple * magnitude
            if (image_side - 1) // step <= max_lines:  # lines at step, 2*step, ... below the edge
                return step
        magnitude *= 10


def draw_grid(image: Image.Image, scale: float, step: int) -> Image.Image:
    """Draw lines every `step` image pixels, labeled with image coordinates.

    `scale` is image pixels per preview pixel. Numbers sit along the top edge
    (x) and the left edge (y), inside the picture, so its size doesn't change.
    """
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))  # drawn separately, then blended
    draw = ImageDraw.Draw(overlay)
    font = ImageFont.load_default(size=GRID_FONT_SIZE)
    width, height = image.size

    def label(left: float, top: float, text: str) -> None:
        """Number just right of/below a line; flipped to the other side near the edge."""
        _, _, text_width, text_height = draw.textbbox((0, 0), text, font=font)
        if left + text_width + 2 > width:
            left -= text_width + 6
        if top + text_height + 2 > height:
            top -= text_height + 6
        draw.rectangle(
            (left - 1, top - 1, left + text_width + 1, top + text_height + 1), GRID_LABEL_BOX
        )
        draw.text((left, top), text, font=font, fill=GRID_LABEL_TEXT)

    for x in range(step, round(width * scale), step):  # x in image pixels
        left = round(x / scale)
        draw.line((left, 0, left, height - 1), fill=GRID_LINE_COLOR)
        label(left + 3, 2, str(x))
    for y in range(step, round(height * scale), step):
        top = round(y / scale)
        draw.line((0, top, width - 1, top), fill=GRID_LINE_COLOR)
        label(3, top + 3, str(y))

    return Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")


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
