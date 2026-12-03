"""Plain geometry for drawing tools: no GIMP, no MCP, so it is easy to unit-test.

GIMP draws curves from Bezier control points: for each point the curve passes
through (an "anchor"), a handle before it and a handle after it, which pull the
curve into shape. In GIMP's Paths tool a person places the handles by dragging;
smooth_controls places them for points the model gives.
"""

from collections.abc import Sequence

Point = Sequence[float]  # [x, y]


def smooth_controls(points: Sequence[Point], *, closed: bool) -> list[list[float]]:
    """Control points for a smooth curve through every point, 3 per point.

    Returns [handle before, the point, handle after] for each point, in order: the
    layout GIMP's path strokes take (verified). Uses Catmull-Rom: at each point the
    curve runs parallel to the line from the previous point to the next, and the
    handles sit (next - previous) / 6 away on either side. (Catmull-Rom's direction
    is (next - previous) / 2; a Bezier handle is a third of that, hence 6.)

    closed=True joins the last point back to the first, so the ends wrap around.
    Open curves use the end point itself as its missing neighbor.
    """
    count = len(points)

    def neighbor(index: int) -> Point:
        if closed:
            return points[index % count]  # -1 is the last point, count is the first
        return points[min(max(index, 0), count - 1)]

    controls: list[list[float]] = []
    for index, (x, y) in enumerate(points):
        (before_x, before_y), (after_x, after_y) = neighbor(index - 1), neighbor(index + 1)
        dx, dy = (after_x - before_x) / 6, (after_y - before_y) / 6
        controls += [
            [round(x - dx, 2), round(y - dy, 2)],
            [x, y],
            [round(x + dx, 2), round(y + dy, 2)],
        ]
    return controls


def is_power_of_two(size: int) -> bool:
    """True for 1, 2, 4, ... 512, 1024, 2048: the sizes game engines prefer for textures."""
    return size > 0 and size & (size - 1) == 0  # one bit set, e.g. 512 = 0b1000000000


def nearest_power_of_two(size: int) -> int:
    """The power of two closest to `size` (the bigger one on a tie): 600 -> 512, 800 -> 1024."""
    lower = 1 << (size.bit_length() - 1)  # the highest power of two <= size
    return lower if size - lower < lower * 2 - size else lower * 2
