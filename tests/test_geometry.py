"""The curve math (gimp_mcp/geometry.py)."""

import pytest

from gimp_mcp.geometry import is_power_of_two, nearest_power_of_two, smooth_controls

SMILE = [[190, 330], [256, 370], [322, 330]]  # left corner, bottom middle, right corner


@pytest.mark.parametrize("closed", [False, True])
def test_the_curve_passes_through_every_point(closed: bool):
    controls = smooth_controls(SMILE, closed=closed)

    assert len(controls) == 3 * len(SMILE)
    assert controls[1::3] == SMILE  # every middle one of each three is the point itself


def test_a_smile_is_lowest_at_its_middle_point():
    # Handles level with the middle point: the curve bottoms out there, not lower.
    before, middle, after = smooth_controls(SMILE, closed=False)[3:6]

    assert before[1] == middle[1] == after[1] == 370
    assert before[0] < middle[0] < after[0]


def test_points_on_a_line_give_a_straight_curve():
    points = [[0, 0], [10, 20], [20, 40], [30, 60]]

    for x, y in smooth_controls(points, closed=False):
        # Every handle is on the line y = 2x too (handles are rounded to 0.01 px).
        assert y == pytest.approx(2 * x, abs=0.02)


def test_open_ends_point_toward_their_neighbor():
    controls = smooth_controls([[0, 0], [60, 0], [120, 0]], closed=False)

    assert controls[2] == [10.0, 0.0]  # after the first point: (60 - 0) / 6
    assert controls[-3] == [110.0, 0.0]  # before the last point


def test_closed_curves_wrap_around():
    square = [[0, 0], [60, 0], [60, 60], [0, 60]]
    controls = smooth_controls(square, closed=True)

    # The first point's neighbors are the last point (0, 60) and the second (60, 0).
    assert controls[0] == [-10.0, 10.0]
    assert controls[2] == [10.0, -10.0]


@pytest.mark.parametrize(
    ("size", "expected"),
    [(1, True), (512, True), (2048, True), (0, False), (600, False), (96, False)],
)
def test_power_of_two(size: int, expected: bool):
    assert is_power_of_two(size) is expected


@pytest.mark.parametrize(
    ("size", "nearest"), [(512, 512), (600, 512), (800, 1024), (768, 1024), (3, 4), (1, 1)]
)
def test_nearest_power_of_two(size: int, nearest: int):
    assert nearest_power_of_two(size) == nearest
