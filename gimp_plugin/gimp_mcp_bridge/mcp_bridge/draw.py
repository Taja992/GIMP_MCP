"""Adding to an image: draw_shape (also vector shapes), fill, draw_gradient, add_text."""

import contextlib
from collections.abc import Generator

import gi

from mcp_bridge.common import (
    CommandError,
    JsonDict,
    became_pixels,
    changed_layer,
    close_names,
    find_image,
    find_layer,
    is_allowed_color,
    is_hex_color,
    is_point,
    is_see_through,
    new_layer,
    one_undo_step,
    optional_hex,
    plain_paint,
    read_flag,
    read_name,
    read_number,
    read_stroke_width,
    require_choice,
    require_int,
    require_size,
    selection_box,
    selection_kept,
    set_vector_style,
    use_paint_color,
    user_context_kept,
)

# Pick which versions of GIMP's libraries to load *before* importing them.
gi.require_version("Gimp", "3.0")
gi.require_version("Gegl", "0.4")
gi.require_version("Babl", "0.1")
from gi.repository import Gegl, Gimp  # noqa: E402  (after require_version)

BOX_SHAPES = ("rectangle", "ellipse")  # placed with x, y, width, height (top-left box)
POINT_SHAPES = ("line", "polygon", "curve", "closed_curve")  # placed with points
OPEN_SHAPES = ("line", "curve")  # don't loop back: outline only, no fill
CURVE_SHAPES = ("curve", "closed_curve")  # come with "controls" (the server works them out)
BOX_KEYS = ("x", "y", "width", "height")


def read_points(args: JsonDict, shape: str) -> list[list[float]]:
    """args["points"]: the [x, y] points a line, polygon or curve goes through."""
    points = args.get("points")
    minimum = 2 if shape == "line" else 3
    if not isinstance(points, list) or len(points) < minimum or not all(map(is_point, points)):
        raise CommandError(
            "InvalidArgument",
            f"a {shape} needs 'points': a list of at least {minimum} [x, y] pairs",
            'e.g. {"points": [[10, 10], [200, 10], [100, 150]]}',
        )
    return [[float(x), float(y)] for x, y in points]


def read_controls(args: JsonDict, points: list[list[float]]) -> list[list[float]]:
    """args["controls"]: a curve's Bezier control points, 3 per point.

    Each three are (handle before, the point, handle after); the MCP server works
    them out from the points (geometry.smooth_controls).
    """
    controls = args.get("controls")
    if (
        not isinstance(controls, list)
        or len(controls) != 3 * len(points)
        or not all(map(is_point, controls))
    ):
        raise CommandError(
            "InvalidArgument",
            f"a curve needs 'controls': 3 [x, y] pairs per point ({3 * len(points)} here)",
            "The MCP server's draw_shape tool adds them; send curves through it.",
        )
    return [[float(x), float(y)] for x, y in controls]


def read_shape_args(args: JsonDict) -> tuple[str, str | None, str | None, int]:
    """Check shape, colors and outline width; return them. Changes nothing in GIMP."""
    shape = args.get("shape")
    if shape not in BOX_SHAPES + POINT_SHAPES:
        raise CommandError(
            "InvalidArgument",
            f"unknown shape {shape!r}",
            f"Use one of: {', '.join(BOX_SHAPES + POINT_SHAPES)}.",
        )
    fill = optional_hex(args, "fill_color")
    stroke = optional_hex(args, "stroke_color")
    if shape in OPEN_SHAPES and (stroke is None or fill is not None):
        raise CommandError(
            "InvalidArgument",
            f"a {shape} needs 'stroke_color' and no 'fill_color' (it doesn't loop back)",
            f'e.g. {{"shape": "{shape}", "points": [[0, 0], [50, 40], [100, 0]], '
            '"stroke_color": "#000000"}. To fill, use polygon or closed_curve.',
        )
    if fill is None and stroke is None:
        raise CommandError(
            "InvalidArgument",
            "give 'fill_color', 'stroke_color' (the outline) or both",
            'e.g. {"fill_color": "#ffcc00", "stroke_color": "#000000"}',
        )
    width = read_stroke_width(args)
    if shape in BOX_SHAPES:
        not_for_shape: tuple[str, ...] = ("points", "controls")
    elif shape in CURVE_SHAPES:
        not_for_shape = BOX_KEYS
    else:
        not_for_shape = (*BOX_KEYS, "controls")
    wrong_keys = [key for key in not_for_shape if key in args]
    if wrong_keys:  # e.g. points for an ellipse: say how this shape is placed
        uses = "x, y, width, height" if shape in BOX_SHAPES else "points"
        raise CommandError(
            "InvalidArgument",
            f"a {shape} is placed with {uses}, not {', '.join(wrong_keys)}",
            "rectangle/ellipse: x, y, width, height; line/polygon/curve/closed_curve: points.",
        )
    return shape, fill, stroke, width


def paint_target(args: JsonDict, default_name: str) -> tuple[Gimp.Image, Gimp.Layer | None, str]:
    """The image to paint in, the layer to paint on (None = make a new one) and its name."""
    name = read_name(args)
    layer_id = args.get("layer_id")
    if layer_id is None:
        return find_image(args), None, name or default_name
    if name is not None:
        raise CommandError(
            "InvalidArgument",
            "'name' names a new layer, so it can't be used with 'layer_id'",
            "Leave out layer_id to draw on a new layer with this name.",
        )
    layer = find_layer(layer_id)
    if layer.is_group():
        raise CommandError(
            "InvalidArgument",
            f"layer {layer_id} is a layer group, which can't be painted on",
            "Use the id of one of its layers (see get_image_state), or leave out layer_id.",
        )
    return layer.get_image(), layer, layer.get_name()


def paint(layer: Gimp.Layer, color: str, stroke: bool) -> None:
    """Fill (or outline, if `stroke`) the current selection on `layer` in `color`."""
    use_paint_color(color)
    if stroke:
        layer.edit_stroke_selection()
    else:
        layer.edit_fill(Gimp.FillType.FOREGROUND)


def draw_box_shape(
    layer: Gimp.Layer,
    shape: str,
    box: tuple[int, int, int, int],
    fill: str | None,
    stroke: str | None,
    width: int,
) -> None:
    """A rectangle or ellipse filling the box; its outline stays inside the box."""
    image = layer.get_image()
    select = image.select_rectangle if shape == "rectangle" else image.select_ellipse
    x, y, w, h = box
    if fill is not None:
        select(Gimp.ChannelOps.REPLACE, x, y, w, h)
        paint(layer, fill, stroke=False)
    if stroke is not None:
        if width * 2 >= min(w, h):  # the outline covers the whole shape
            select(Gimp.ChannelOps.REPLACE, x, y, w, h)
            paint(layer, stroke, stroke=False)
        else:  # GIMP centers the outline on the edge, so move the edge in by half
            half = width / 2
            select(Gimp.ChannelOps.REPLACE, x + half, y + half, w - width, h - width)
            paint(layer, stroke, stroke=True)


def add_path(image: Gimp.Image, name: str, controls: list[list[float]], closed: bool) -> Gimp.Path:
    """A new path in the image through Bezier control points, 3 per point.

    Each three are (handle before, the point, handle after); straight segments
    repeat the point as its own handles.
    """
    path = Gimp.Path.new(image, name)
    image.insert_path(path, None, 0)
    flat = [value for point in controls for value in point]  # GIMP wants x1, y1, x2, ...
    try:
        path.stroke_new_from_points(Gimp.PathStrokeType.BEZIER, flat, closed)
    except Exception:
        image.remove_path(path)  # don't leave an empty path behind
        raise
    return path


def box_path(
    image: Gimp.Image, name: str, shape: str, box: tuple[float, float, float, float]
) -> Gimp.Path:
    """A closed path around the box x, y, w, h: a rectangle, or the ellipse inside it."""
    x, y, w, h = box
    if shape == "ellipse":
        path = Gimp.Path.new(image, name)
        image.insert_path(path, None, 0)
        path.bezier_stroke_new_ellipse(x + w / 2, y + h / 2, w / 2, h / 2, 0.0)  # center, radii
        return path
    corners = [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]
    return add_path(image, name, [corner for corner in corners for _ in range(3)], closed=True)


def draw_point_shape(
    layer: Gimp.Layer,
    shape: str,
    controls: list[list[float]],
    fill: str | None,
    stroke: str | None,
) -> None:
    """A line, polygon or curve along a GIMP path; outlines are centered on it.

    `controls` are the path's Bezier control points, 3 per point (handle before, the
    point, handle after). Closed shapes are filled by turning the path into a selection.
    """
    image = layer.get_image()
    path = add_path(image, shape, controls, closed=shape not in OPEN_SHAPES)
    try:
        if fill is not None:  # closed shapes only (read_shape_args refuses the others)
            image.select_item(Gimp.ChannelOps.REPLACE, path)
            paint(layer, fill, stroke=False)
        if stroke is not None:
            Gimp.Selection.none(image)  # a selection would clip the stroke
            use_paint_color(stroke)
            layer.edit_stroke_item(path)
    finally:
        image.remove_path(path)


def read_vector(args: JsonDict, fill: str | None, stroke: str | None) -> bool:
    """args["vector"], after checking that the other arguments fit a vector shape."""
    vector = read_flag(args, "vector")
    if not vector:
        return False
    if args.get("layer_id") is not None:
        raise CommandError(
            "InvalidArgument",
            "a vector shape is always a new layer, so 'vector' can't be used with 'layer_id'",
            "Leave out layer_id (give 'name' to name the new layer), or leave out vector.",
        )
    see_through = [c for c in (fill, stroke) if c is not None and is_see_through(c)]
    if see_through:
        raise CommandError(
            "InvalidArgument",
            f"vector shapes take solid colors, not {see_through[0]}: GIMP ignores the "
            "see-through part there",
            "Use the solid color (#rrggbb), then update_layer(layer_id=..., opacity=50) "
            "to fade the whole shape.",
        )
    return True


def draw_vector_shape(
    image: Gimp.Image,
    name: str,
    shape: str,
    box: tuple[int, int, int, int],
    controls: list[list[float]],
    fill: str | None,
    stroke: str | None,
    width: int,
) -> Gimp.Layer:
    """The shape as a GIMP vector layer on top: it stays editable and sharp when scaled.

    Box shapes are placed by `box`, the others by `controls`. The layer is named after
    its path, which stays in the image's Paths (GIMP's way). Box outlines stay inside
    the box, as in draw_box_shape.
    """
    if shape in BOX_SHAPES:
        x, y, w, h = box
        if stroke is not None and width * 2 >= min(w, h):  # the outline covers the shape
            fill, stroke, inset = stroke, None, 0.0
        else:  # the outline is centered on the path: move the path in by half its width
            inset = width / 2 if stroke is not None else 0.0
        path = box_path(image, name, shape, (x + inset, y + inset, w - 2 * inset, h - 2 * inset))
    else:
        path = add_path(image, name, controls, closed=shape not in OPEN_SHAPES)
    layer = Gimp.VectorLayer.new(image, path)
    image.insert_layer(layer, None, 0)
    layer.set_enable_fill(False)  # a new vector layer starts with a white fill and black outline
    layer.set_enable_stroke(False)
    set_vector_style(layer, fill=fill, stroke=stroke, width=width if stroke else None)
    return layer


def handle_draw_shape(args: JsonDict) -> JsonDict:
    """Draw a rectangle, ellipse, line, polygon or curve on a new layer (or on layer_id).

    vector=true makes a GIMP vector layer instead of pixels. One undo step. The
    user's colors, line settings and selection are kept.
    """
    shape, fill, stroke, width = read_shape_args(args)
    vector = read_vector(args, fill, stroke)
    if shape in BOX_SHAPES:
        x, y = (require_int(args.get(k), k, example=10) for k in ("x", "y"))
        box = (
            x,
            y,
            require_size(args.get("width"), "width"),
            require_size(args.get("height"), "height"),
        )
        controls: list[list[float]] = []
    else:
        points = read_points(args, shape)
        if shape in CURVE_SHAPES:
            controls = read_controls(args, points)
        else:  # straight segments: both handles on the point itself
            controls = [point for point in points for _ in range(3)]
        xs, ys = [x for x, _ in points], [y for _, y in points]
        box = (round(min(xs)), round(min(ys)), round(max(xs) - min(xs)), round(max(ys) - min(ys)))
    image, layer, name = paint_target(args, default_name=shape)

    with one_undo_step(image):
        if vector:
            layer = draw_vector_shape(image, name, shape, box, controls, fill, stroke, width)
        else:
            if layer is None:
                layer = new_layer(image, name)
            with user_context_kept(), selection_kept(image):
                Gimp.context_set_antialias(True)  # smooth edges (selections read it when made)
                Gimp.context_set_line_width_unit(Gimp.Unit.pixel())
                Gimp.context_set_line_width(float(width))
                Gimp.context_set_stroke_method(Gimp.StrokeMethod.LINE)
                if shape in BOX_SHAPES:
                    draw_box_shape(layer, shape, box, fill, stroke, width)
                else:
                    draw_point_shape(layer, shape, controls, fill, stroke)
    return {
        "image_id": image.get_id(),
        "layer_id": layer.get_id(),
        "layer_name": layer.get_name(),  # GIMP adds " #1" to a repeated name
        "shape": shape,
        "box": dict(zip(BOX_KEYS, box, strict=True)),
        "vector": vector,
        **became_pixels(layer),  # drawing on a vector layer with layer_id makes it pixels
    }


def find_pattern(name: object) -> Gimp.Pattern:
    """GIMP's pattern with this exact name, or InvalidArgument listing close (or all) names."""
    pattern = Gimp.Pattern.get_by_name(name) if isinstance(name, str) and name else None
    if pattern is None:
        all_names = [p.get_name() for p in Gimp.patterns_get_list("")]
        close = close_names(name, all_names)
        names = close or all_names
        raise CommandError(
            "InvalidArgument",
            f"no pattern named {name!r}",
            f"{'Close names' if close else 'Patterns'}: {', '.join(names)}.",
        )
    return pattern


def fill_with_pattern(layer: Gimp.Layer, pattern: Gimp.Pattern) -> JsonDict:
    """Fill the selection (or the layer) with a pattern; what the reply says about it.

    GIMP's Edit > Fill with Pattern: the pattern repeats from the layer's top-left
    corner, so a canvas-sized layer repeats evenly as a texture only when the
    pattern's size divides the canvas (verified).
    """
    with user_context_kept():
        plain_paint(opacity=100.0)
        Gimp.context_set_pattern(pattern)
        layer.edit_fill(Gimp.FillType.PATTERN)
    _, width, height, _ = pattern.get_info()  # (ok, width, height, bytes per pixel)
    image = layer.get_image()
    _, x, y = layer.get_offsets()
    canvas = (image.get_width(), image.get_height())
    covers = (x, y) == (0, 0) and (layer.get_width(), layer.get_height()) == canvas
    return {
        "pattern": pattern.get_name(),
        "pattern_size": {"width": width, "height": height},
        "repeats_evenly": covers and canvas[0] % width == 0 and canvas[1] % height == 0,
    }


def handle_fill(args: JsonDict) -> JsonDict:
    """Fill the selection (or the whole layer) with a color or a pattern; "transparent" erases.

    Without layer_id the fill goes on a new layer on top (like draw_shape). Erasing
    needs layer_id: a new layer is empty already. One undo step; the user's colors kept.
    """
    color, pattern_name = args.get("color"), args.get("pattern")
    if (color is None) == (pattern_name is None):
        raise CommandError(
            "InvalidArgument",
            "give either 'color' or 'pattern' (one of them)",
            'e.g. {"color": "#ff8800"} or {"pattern": "Bricks"}',
        )
    pattern = find_pattern(pattern_name) if pattern_name is not None else None
    if pattern is None and (not isinstance(color, str) or not is_allowed_color(color)):
        raise CommandError(
            "InvalidArgument",
            f"'color' must be a hex color or 'transparent', not {color!r}",
            'e.g. {"color": "#ff8800"}',
        )
    image, layer, name = paint_target(args, default_name="fill")
    if color == "transparent" and layer is None:
        raise CommandError(
            "InvalidArgument",
            "erasing ('transparent') needs a 'layer_id': a new layer is empty already",
            "Give the id of the layer to cut the hole in (see get_image_state).",
        )
    pattern_info: JsonDict = {}
    with one_undo_step(image):
        if layer is None:
            layer = new_layer(image, name)
        if pattern is not None:
            pattern_info = fill_with_pattern(layer, pattern)
        elif color == "transparent":
            if not layer.has_alpha():  # without alpha, clearing paints the background color
                layer.add_alpha()
            layer.edit_clear()
        elif isinstance(color, str):  # always, after the check above; tells Pyright the type
            with user_context_kept():
                use_paint_color(color)
                layer.edit_fill(Gimp.FillType.FOREGROUND)
    # selection None: the whole layer
    return {**changed_layer(layer), **pattern_info, "selection": selection_box(image)}


GRADIENT_SHAPES = {shape.value_nick: shape for shape in Gimp.GradientType}
MAX_GRADIENT_COLORS = 16


def read_gradient_colors(args: JsonDict) -> list[str]:
    """args["colors"]: 2 to MAX_GRADIENT_COLORS hex colors, spread evenly."""
    colors = args.get("colors")
    if (
        not isinstance(colors, list)
        or not 2 <= len(colors) <= MAX_GRADIENT_COLORS
        or not all(is_hex_color(color) for color in colors)
    ):
        raise CommandError(
            "InvalidArgument",
            f"'colors' must be a list of 2 to {MAX_GRADIENT_COLORS} hex colors",
            'e.g. {"colors": ["#87ceeb", "#ffffff"]}',
        )
    return colors


def read_gradient_line(args: JsonDict, image: Gimp.Image) -> tuple[list[float], list[float]]:
    """Start and end points (image pixels); both left out = top edge to bottom edge."""
    start, end = args.get("start"), args.get("end")
    if start is None and end is None:
        return [0.0, 0.0], [0.0, float(image.get_height())]
    if not (is_point(start) and is_point(end)):
        raise CommandError(
            "InvalidArgument",
            "give both 'start' and 'end' as [x, y], or neither (top to bottom)",
            'e.g. {"start": [0, 0], "end": [512, 0]} for left to right',
        )
    return [float(v) for v in start], [float(v) for v in end]


@contextlib.contextmanager
def temporary_gradient(colors: list[str]) -> Generator[Gimp.Gradient]:
    """A GIMP gradient through these colors (evenly spaced), deleted afterwards."""
    gradient = Gimp.Gradient.new("gimp-mcp temporary")
    try:
        segments = len(colors) - 1
        if segments > 1:
            gradient.segment_range_split_uniform(0, 0, segments)
        for index in range(segments):
            gradient.segment_set_left_color(index, Gegl.Color.new(colors[index]))
            gradient.segment_set_right_color(index, Gegl.Color.new(colors[index + 1]))
        yield gradient
    finally:
        gradient.delete()  # a new gradient is a saved resource: don't leave it behind


def handle_draw_gradient(args: JsonDict) -> JsonDict:
    """Paint a gradient through the colors, on a new layer (or layer_id), inside the selection.

    The colors' own alpha is kept (gradients honor it, unlike fills). One undo step.
    """
    colors = read_gradient_colors(args)
    shape = require_choice(args.get("shape", "linear"), "shape", tuple(GRADIENT_SHAPES))
    image, layer, name = paint_target(args, default_name="gradient")
    start, end = read_gradient_line(args, image)
    with one_undo_step(image):
        if layer is None:
            layer = new_layer(image, name)
        _, offset_x, offset_y = layer.get_offsets()  # the fill takes layer coordinates
        with user_context_kept(), temporary_gradient(colors) as gradient:
            plain_paint(opacity=100.0)
            Gimp.context_set_gradient(gradient)
            layer.edit_gradient_fill(
                GRADIENT_SHAPES[shape],
                0.0,  # offset
                False,  # supersample
                1,  # supersample max depth
                0.0,  # supersample threshold
                False,  # dither
                start[0] - offset_x,
                start[1] - offset_y,
                end[0] - offset_x,
                end[1] - offset_y,
            )
    return {
        **changed_layer(layer),
        "shape": shape,
        "start": start,
        "end": end,
        "selection": selection_box(image),  # None: the whole layer
    }


JUSTIFY = {
    "left": Gimp.TextJustification.LEFT,
    "center": Gimp.TextJustification.CENTER,
    "right": Gimp.TextJustification.RIGHT,
}
MAX_TEXT_SIZE = 2000  # px (server: same)


def find_font(name: object) -> Gimp.Font:
    """The installed font with this exact name, or InvalidArgument listing close names."""
    font = Gimp.Font.get_by_name(name) if isinstance(name, str) and name else None
    if font is None:
        close = close_names(name, [f.get_name() for f in Gimp.fonts_get_list("")])[:10]
        raise CommandError(
            "InvalidArgument",
            f"no font named {name!r}",
            f"Close names: {', '.join(close)}." if close else 'Try "Sans-serif" or "Serif".',
        )
    return font


def handle_add_text(args: JsonDict) -> JsonDict:
    """Add a text layer. x/y left out = centered on the canvas that way."""
    text = args.get("text")
    if not isinstance(text, str) or not text.strip():
        raise CommandError("InvalidArgument", "'text' must be some text", 'e.g. {"text": "Hello"}')
    size = read_number(args, "size", 1, MAX_TEXT_SIZE)
    size = 48.0 if size is None else size
    color = optional_hex(args, "color") or "#000000"
    font = find_font(args.get("font", "Sans-serif"))
    align = require_choice(args.get("align", "left"), "align", (*JUSTIFY,))
    box_width, box_height = args.get("box_width"), args.get("box_height")
    if (box_width is None) != (box_height is None):
        raise CommandError(
            "InvalidArgument",
            "give both 'box_width' and 'box_height' (text wraps inside the box) or neither",
            'e.g. {"box_width": 300, "box_height": 120}',
        )
    box = None
    if box_width is not None:
        box = (require_size(box_width, "box_width"), require_size(box_height, "box_height"))
    x, y = args.get("x"), args.get("y")
    x = None if x is None else require_int(x, "x", example=10)
    y = None if y is None else require_int(y, "y", example=10)
    name = read_name(args)
    image = find_image(args)

    with one_undo_step(image):  # everything is checked: nothing below should fail halfway
        layer = Gimp.TextLayer.new(image, text, font, float(size), Gimp.Unit.pixel())
        image.insert_layer(layer, None, 0)
        layer.set_color(Gegl.Color.new(color))
        layer.set_justification(JUSTIFY[align])
        if box is not None:
            layer.resize(float(box[0]), float(box[1]))  # a fixed box: the text wraps inside
        if x is None:  # centered, now that the text's size is known
            x = (image.get_width() - layer.get_width()) // 2
        if y is None:
            y = (image.get_height() - layer.get_height()) // 2
        layer.set_offsets(x, y)
        if name is not None:
            layer.set_name(name)
    # "box" = where the text landed, the same key as draw_shape's (the server's placement line)
    text_box = (x, y, layer.get_width(), layer.get_height())
    return {
        **changed_layer(layer),
        "font": font.get_name(),
        "box": dict(zip(BOX_KEYS, text_box, strict=True)),
    }
