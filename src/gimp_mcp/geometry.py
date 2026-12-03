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
