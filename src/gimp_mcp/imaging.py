"""Image processing for what the model sees (Pillow). No MCP or GIMP code here."""

import io
from dataclasses import dataclass

from PIL import Image, ImageChops, ImageDraw, ImageFont

CHECKER_SQUARE = 8  # checkerboard square size, in preview pixels
CHECKER_LIGHT = (255, 255, 255)  # same look as GIMP's transparent canvas
CHECKER_DARK = (204, 204, 204)

GRID_MAX_LINES = 8  # at most this many lines across the longest side
GRID_MIN_SPACING = 40  # preview pixels between lines, so labels don't overlap
GRID_LINE_COLOR = (255, 0, 255, 200)  # see-through magenta, like guides in image editors
GRID_LABEL_BOX = (0, 0, 0, 170)  # dark box behind each number: readable on any image
GRID_LABEL_TEXT = (255, 255, 255, 255)
GRID_FONT_SIZE = 11

LAYOUTS = ("side by side", "stacked")  # how a comparison places its two pictures
COMPARE_GAP = 8  # preview pixels between the two pictures
COMPARE_LABEL_HEIGHT = 18  # strip above each picture for its label
COMPARE_BACKGROUND = (64, 64, 64)  # dark grey: clearly not part of either picture
COMPARE_LABEL_TEXT = (255, 255, 255)
COMPARE_FONT_SIZE = 12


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
    image = opened(png)
    original_width, original_height = image.size
    # Shrink one copy first: tiling a big texture before shrinking would need a
    # huge picture in memory (3 x 3 copies of 4096 px = 12288 px per side).
    copy_size = max_size // tiles
    image.thumbnail((copy_size, copy_size), Image.Resampling.LANCZOS)  # keeps the aspect ratio
    if tiles > 1:
        image = tiled(image, tiles)
    image = on_checkerboard(image)

    step = None
    if grid:
        step = grid_step(max(original_width, original_height), max(image.size))
        image = draw_grid(image, scale=original_width / image.width, step=step)

    return Preview(png=png_bytes(image), width=image.width, height=image.height, grid_step=step)


@dataclass(frozen=True)
class Panel:
    """One picture of a comparison: its real size and its size in the preview."""

    width: int
    height: int
    preview_width: int
    preview_height: int


@dataclass(frozen=True)
class Comparison:
    """Two pictures in one preview (a checkpoint and now), and where they differ."""

    png: bytes
    width: int
    height: int
    layout: str  # one of LAYOUTS
    before: Panel
    after: Panel
    same_size: bool  # False: changed_box isn't worked out (pixels don't line up)
    changed_box: tuple[int, int, int, int] | None  # x, y, width, height; None = no change


def make_comparison(
    before_png: bytes, after_png: bytes, max_size: int, labels: tuple[str, str]
) -> Comparison:
    """Put two pictures in one preview of at most `max_size`, each labelled above it.

    Side by side (like GIMP's split view) or one above the other, whichever shows
    them bigger. Never enlarges. When both have the same size, changed_box is the
    box around every pixel that looks different, in real image pixels.
    """
    before, after = opened(before_png), opened(after_png)
    same_size = before.size == after.size
    box = changed_box(before, after) if same_size else None
    layout = best_layout(before.size, after.size, max_size)
    panels = []
    for image in (before, after):
        small = image.copy()
        small.thumbnail(panel_box(layout, max_size), Image.Resampling.LANCZOS)
        panels.append(on_checkerboard(small))
    sheet = comparison_sheet(panels, labels, layout)
    return Comparison(
        png=png_bytes(sheet),
        width=sheet.width,
        height=sheet.height,
        layout=layout,
        before=Panel(before.width, before.height, panels[0].width, panels[0].height),
        after=Panel(after.width, after.height, panels[1].width, panels[1].height),
        same_size=same_size,
        changed_box=box,
    )


def changed_box(before: Image.Image, after: Image.Image) -> tuple[int, int, int, int] | None:
    """Where two same-sized pictures look different: (x, y, width, height), or None.

    Compares what shows, color times opacity plus the opacity itself, so a color
    hidden under fully transparent pixels doesn't count as a change.
    """
    boxes = [
        ImageChops.difference(old, new).getbbox()  # (left, top, right, bottom) of non-zero pixels
        for old, new in zip(visible_parts(before), visible_parts(after), strict=True)
    ]
    found = [box for box in boxes if box is not None]
    if not found:
        return None
    left, top = min(box[0] for box in found), min(box[1] for box in found)
    right, bottom = max(box[2] for box in found), max(box[3] for box in found)
    return (left, top, right - left, bottom - top)


def visible_parts(image: Image.Image) -> tuple[Image.Image, Image.Image]:
    """The color as it shows (over black, so see-through parts count less) and the opacity."""
    black = Image.new("RGBA", image.size, (0, 0, 0, 255))
    return Image.alpha_composite(black, image).convert("RGB"), image.getchannel("A")


def panel_box(layout: str, max_size: int) -> tuple[int, int]:
    """The most room one picture gets in a layout, leaving space for the labels and the gap."""
    half = (max_size - COMPARE_GAP) // 2
    if layout == "side by side":
        return (half, max_size - COMPARE_LABEL_HEIGHT)
    return (max_size, half - COMPARE_LABEL_HEIGHT)


def fitted_area(size: tuple[int, int], box: tuple[int, int]) -> float:
    """How many preview pixels a picture of `size` covers once shrunk into `box`."""
    width, height = size
    scale = min(box[0] / width, box[1] / height, 1.0)  # 1.0: never enlarged
    return width * height * scale * scale


def best_layout(before: tuple[int, int], after: tuple[int, int], max_size: int) -> str:
    """The layout that shows both pictures biggest; side by side when it's a tie."""
    return max(
        LAYOUTS,  # max keeps the first of equals: "side by side"
        key=lambda layout: (
            fitted_area(before, panel_box(layout, max_size))
            + fitted_area(after, panel_box(layout, max_size))
        ),
    )


def comparison_sheet(
    panels: list[Image.Image], labels: tuple[str, str], layout: str
) -> Image.Image:
    """The two shrunk pictures on a dark background, each with its label above it."""
    first, second = panels
    if layout == "side by side":
        size = (
            first.width + COMPARE_GAP + second.width,
            COMPARE_LABEL_HEIGHT + max(first.height, second.height),
        )
        spots = [(0, COMPARE_LABEL_HEIGHT), (first.width + COMPARE_GAP, COMPARE_LABEL_HEIGHT)]
        rooms = [first.width, second.width]
    else:
        size = (
            max(first.width, second.width),
            2 * COMPARE_LABEL_HEIGHT + first.height + COMPARE_GAP + second.height,
        )
        spots = [
            (0, COMPARE_LABEL_HEIGHT),
            (0, 2 * COMPARE_LABEL_HEIGHT + first.height + COMPARE_GAP),
        ]
        rooms = [size[0], size[0]]
    sheet = Image.new("RGB", size, COMPARE_BACKGROUND)
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=COMPARE_FONT_SIZE)
    for panel, label, (left, top), room in zip(panels, labels, spots, rooms, strict=True):
        sheet.paste(panel, (left, top))
        text = fitting_text(label, room - 4, draw, font)
        draw.text(
            (left + 2, top - COMPARE_LABEL_HEIGHT + 3), text, font=font, fill=COMPARE_LABEL_TEXT
        )
    return sheet


def fitting_text(
    text: str,
    room: float,
    draw: ImageDraw.ImageDraw,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
) -> str:
    """`text`, cut short with "..." if it's wider than `room` pixels."""
    if draw.textlength(text, font=font) <= room:
        return text
    while text and draw.textlength(text + "...", font=font) > room:
        text = text[:-1]
    return text + "..."


class ImageTooLargeError(Exception):
    """The picture has more pixels than Pillow will open (its guard against "zip bombs")."""


def opened(png: bytes) -> Image.Image:
    """The PNG as an RGBA picture: one known format, whatever GIMP saved.

    Raises ImageTooLargeError above Pillow's limit (about 179 million pixels). Pillow's
    own error isn't an OSError, so callers that catch "unreadable file" would miss it.
    """
    try:
        with Image.open(io.BytesIO(png)) as picture:
            return picture.convert("RGBA")
    except Image.DecompressionBombError as error:
        limit = 2 * (Image.MAX_IMAGE_PIXELS or 0)  # Pillow refuses above twice its warning size
        raise ImageTooLargeError(
            f"the image has more than {limit:,} pixels, too many to preview"
        ) from error


def on_checkerboard(image: Image.Image) -> Image.Image:
    """Paint (partly) transparent areas over a checkerboard; an opaque picture stays as it is.

    Many vision models show transparent pixels as black, which looks like real content.
    """
    fully_opaque = image.getchannel("A").getextrema() == (255, 255)  # (lowest, highest) alpha
    if fully_opaque:
        return image.convert("RGB")  # no alpha needed: smaller file
    board = checkerboard(image.size)
    board.paste(image, mask=image)  # the alpha channel decides how much shows through
    return board


def png_bytes(image: Image.Image) -> bytes:
    """The picture saved as PNG."""
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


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
