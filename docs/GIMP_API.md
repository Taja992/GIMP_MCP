# GIMP 3.2 API — verified patterns

Every pattern here was **run against GIMP 3.2.6** by [experiments/verify_gimp_api.py](../experiments/verify_gimp_api.py). Re-run it after a GIMP update. Later this becomes the cheatsheet MCP resource for the model.

## Setup (every file that uses GIMP)

```python
import gi

gi.require_version("Gimp", "3.0")  # API version is 3.0 even on GIMP 3.2
gi.require_version("Gegl", "0.4")
from gi.repository import Gegl, Gimp, Gio
```

Call `Gegl.init(None)` once before using GEGL directly (e.g. `Gegl.has_operation`).

## Create an image with a layer (direct object API)

```python
image = Gimp.Image.new(256, 256, Gimp.ImageBaseType.RGB)
layer = Gimp.Layer.new(
    image, "Background", 256, 256, Gimp.ImageType.RGB_IMAGE, 100.0, Gimp.LayerMode.NORMAL
)
image.insert_layer(layer, None, 0)  # parent=None (top level), position 0 (top)
layer.fill(Gimp.FillType.WHITE)
```

## Call any PDB procedure (generic pattern)

```python
procedure = Gimp.get_pdb().lookup_procedure("gimp-drawable-edit-fill")  # None if missing
config = procedure.create_config()
config.set_property("drawable", layer)  # argument names use dashes
config.set_property("fill-type", Gimp.FillType.FOREGROUND)
result = procedure.run(config)
status = result.index(0)  # index 0 is always the status
assert status == Gimp.PDBStatusType.SUCCESS
```

- `Gimp.get_pdb().procedure_exists(name)` checks a name.
- `[spec.name for spec in procedure.get_arguments()]` lists argument names.

## Selections and colors

```python
image.select_rectangle(Gimp.ChannelOps.REPLACE, x, y, width, height)
Gimp.Selection.none(image)
Gimp.context_set_foreground(Gegl.Color.new("#ff0000"))  # colors are Gegl.Color, from hex
```

Fills and filters only affect the selection when one exists.

**Color names trap (verified 3.2.6):** `Gegl.Color.new(name)` does **not** fail on names it doesn't know. It silently returns semi-transparent cyan `[0, 1, 1, 0.67]` (only a GEGL-WARNING on the terminal). GEGL knows just the 16 basic web names (black, white, gray, silver, red, maroon, lime, green, olive, yellow, navy, blue, teal, aqua, purple, fuchsia) plus `transparent`/`none`; `green` is web green (dark, `#008000`). `"orange"`, `"cyan"`, `"magenta"`, `"grey"`, `"pink"`, `"brown"`, hex without `#`, and typos all give the cyan. Use hex: `#rgb`, `#rrggbb`, `#rrggbbaa` all work. `"rgb(255,165,0)"` is wrong too (gives 255.0; `rgb()` wants 0–1). `get_rgba()` returns linear-light values (hex `a5` → 0.376, not 0.647). The Python `Gegl.Color` has no `set_string`; `Gegl.Color()` is white. Found by `get_preview`: an orange square showed up cyan.

So the bridge's `execute_python` swaps `Gegl.Color.new` for a hex-only version while the model's code runs (`hex_colors_only()`; assigning `staticmethod(fn)` to the class works, verified), and `tests/test_gimp_traps.py` fails on any non-hex string literal passed to `Gegl.Color.new` in our code.

## GEGL filters (`Gimp.DrawableFilter`)

```python
blur = Gimp.DrawableFilter.new(layer, "gegl:gaussian-blur", "Blur")
config = blur.get_config()
config.set_property("std-dev-x", 12.0)
config.set_property("std-dev-y", 12.0)
layer.merge_filter(blur)  # bake in permanently; append_filter keeps it editable
```

Confirmed available: `gegl:gaussian-blur`, `gegl:tile-seamless`, `gegl:normal-map`, `gegl:perlin-noise`, `gegl:simplex-noise`, `gegl:cell-noise`, `gegl:plasma`, `gegl:noise-solid`, `gegl:tile`, `gegl:buffer-source`, `gegl:crop`, `gegl:write-buffer`. Check others with `Gegl.has_operation(name)`; available doesn't mean `DrawableFilter` accepts it (see "Edges of tileable textures").

## Export

Simple, format picked from the extension:

```python
file = Gio.File.new_for_path(r"C:\path\out.png")
Gimp.file_save(Gimp.RunMode.NONINTERACTIVE, image, file, None)
```

With options, the PNG procedure is **`file-png-export`** (not 2.10's `file-png-save`). Arguments: `run-mode, image, file, options, interlaced, compression, bkgd, offs, phys, time, save-transparent, optimize-palette, format, include-exif, include-iptc, include-xmp, include-color-profile, include-thumbnail, include-comment`.

## Preview export (what the image looks like, original untouched)

```python
copy = image.duplicate()
try:
    merged = copy.merge_visible_layers(Gimp.MergeType.CLIP_TO_IMAGE)  # None if nothing visible
    merged.resize_to_image_size()  # REQUIRED: else it's only as big as the visible content
    Gimp.file_save(Gimp.RunMode.NONINTERACTIVE, copy, Gio.File.new_for_path(path), None)
finally:
    copy.delete()
```

- Without `resize_to_image_size()`, a 300×200 image with a hidden background exported as 50×50 (just the visible layer's area).
- The PNG keeps transparency (RGBA). Works with layer groups. The original's layers, visibility and undo history are unchanged.
- Speed: 4096² noise image ≈ 0.7 s with `file_save`; `file-png-export` with `compression=1` saved only ≈ 0.2 s, so not worth it.

## Finding images

- `Gimp.get_images()` lists **newest first**.
- `Gimp.Image.get_by_id(id)` returns an object **even for ids that don't exist**; check `image.is_valid()`.

## Windows (displays)

- `Gimp.Display.new(image)` opens a window for an image. Headless GIMP (batch mode, no screen) raises `TypeError: constructor returned NULL`; catch it.
- There is **no API to list displays** or ask whether an image has one. `Gimp.Display` has only an `id`; the PDB has `gimp-display-new`, `-delete`, `-present`, `-id-is-valid`, `-get-window-handle`, `gimp-displays-flush`, `gimp-displays-reconnect`.
- So: an image made by code has no window unless that code opened one. gimp-agent uses this to open the final image only when its run created it.

## One layer alone

```python
alone = Gimp.Image.new(image.get_width(), image.get_height(), image.get_base_type())
copy = Gimp.Layer.new_from_drawable(layer, alone)  # keeps offsets, even off-canvas
alone.insert_layer(copy, None, 0)  # always insert it (see below)
copy.set_visible(True)
copy.set_opacity(100.0)
copy.set_mode(Gimp.LayerMode.NORMAL)
# ...merge_visible_layers + resize_to_image_size + file_save, then alone.delete()
```

- Works for hidden layers, layers sticking out past the canvas, and **groups** (the copy is a `GroupLayer` with its children). The original layer and image are unchanged.
- The copy keeps the source's visibility, opacity and mode, hence the three setters.
- A layer made with `new_from_drawable` but **never inserted** leaks: GIMP prints `gegl_tile_cache_destroy: runtime check failed` at quit.

## New image (what `create_canvas` does)

Verified on 3.2.6 (`check_new_canvas` in `verify_gimp_api.py`, and end to end through the bridge):

```python
image = Gimp.Image.new(w, h, Gimp.ImageBaseType.RGB)
image.undo_disable()  # setup isn't an undo step
layer = Gimp.Layer.new(
    image,
    "Background",
    w,
    h,
    Gimp.ImageType.RGB_IMAGE,  # RGBA_IMAGE for transparent
    100.0,
    Gimp.LayerMode.NORMAL,
)
image.insert_layer(layer, None, 0)
Gimp.context_push()  # save the user's context (colors, brush...)
try:
    Gimp.context_set_foreground(Gegl.Color.new("#ff8000"))
    layer.fill(Gimp.FillType.FOREGROUND)  # Gimp.FillType.TRANSPARENT for an RGBA layer
finally:
    Gimp.context_pop()  # the user's foreground is back
image.undo_enable()
image.clean_all()  # not marked as unsaved, like File > New
```

- `context_push`/`context_pop` really restores the foreground color (checked after the fill).
- `layer.get_pixel(x, y)` returns a `Gegl.Color`; a TRANSPARENT fill reads back as `00000000`.
- After `undo_enable()` + `clean_all()`: `image.undo_is_enabled()` is True, `image.is_dirty()` False.

## Shapes (what `draw_shape` does)

Verified on 3.2.6 (`check_draw_shapes` in `verify_gimp_api.py`, and end to end through the bridge):

```python
Gimp.context_push()
Gimp.context_set_antialias(True)  # read when a selection is made: set it first
Gimp.context_set_line_width_unit(Gimp.Unit.pixel())
Gimp.context_set_line_width(4.0)
Gimp.context_set_stroke_method(Gimp.StrokeMethod.LINE)  # or PAINT_METHOD (a brush)
image.select_ellipse(Gimp.ChannelOps.REPLACE, x, y, w, h)  # floats allowed
layer.edit_fill(Gimp.FillType.FOREGROUND)
layer.edit_stroke_selection()  # outline CENTERED on the selection edge
image.select_polygon(Gimp.ChannelOps.REPLACE, [x1, y1, x2, y2, x3, y3])  # flat list
Gimp.context_pop()
```

- An outline is centered on the edge: to keep it inside an `x, y, w, h` box, select the box inset by `width / 2`. A 4 px outline of a 60 px tall ellipse then spans exactly rows y..y+59.
- Line width with unit pixel: a 4 px line covers exactly 4 rows.
- Lines through points: `path = Gimp.Path.new(image, name)`, `image.insert_path(path, None, 0)`, `path.stroke_new_from_points(Gimp.PathStrokeType.BEZIER, control_points, closed)`, `layer.edit_stroke_item(path)`, `image.remove_path(path)`. BEZIER takes **3 control points per anchor** (handle, anchor, handle) as one flat list; repeating the anchor three times gives straight segments. `BEZIER` is the only `PathStrokeType`.
- **Curves:** the control point order per anchor is **(handle before, anchor, handle after)** (verified: anchors (10, 90) and (190, 90) with the inner handles at y = 10 put the curve's middle at y = 30, as the cubic formula says; the other order draws something else). No PDB procedure draws a smooth curve *through* points: `bezier_stroke_cubicto`/`conicto`/`stroke_new_from_points` all take handle positions, which a person drags in the Paths tool. We compute them (`geometry.smooth_controls`, Catmull-Rom).
- A path becomes a selection with `image.select_item(Gimp.ChannelOps.REPLACE, path)` (it closes itself); `draw_shape` fills polygons and closed curves this way.
- GIMP 3.2 also has **vector layers**: shapes that stay editable (see "Vector layers and SVG export" below; used by `draw_shape(vector=true)`).
- Clear the selection before `edit_stroke_item`: strokes and fills are clipped to an existing selection.
- Keep the user's selection: `saved = Gimp.Selection.save(image)` (a new channel; skip if `Gimp.Selection.is_empty(image)`), afterwards `image.select_item(Gimp.ChannelOps.REPLACE, saved)` and `image.remove_channel(saved)`, or `Gimp.Selection.none(image)` if there was none.
- A new RGBA layer starts fully transparent (`00000000`); no fill needed.
- Repeated layer names get " #1", " #2" added by GIMP (`"ellipse"` → `"ellipse #1"`).

## Reading image state

Verified on 3.2.6 (used by `get_image_state`):

- `image.get_width()`, `get_height()`, `get_name()` (`"[Untitled]"` if new), `get_file()` (`None` until saved), `is_dirty()`, `get_base_type().value_nick` (`"rgb"`).
- `image.get_layers()` = top-level layers, **top first**. `image.get_selected_layers()` = the active layer(s).
- Groups: `Gimp.GroupLayer.new(image, name)`, insert children with `image.insert_layer(layer, group, 0)`; `layer.is_group()`, `group.get_children()` (top first), `layer.get_parent()`.
- `layer.get_offsets()` returns **`(ok, x, y)`**; `get_opacity()` is 0–100; `get_mode().value_nick` (`"multiply"`); `get_visible()`, `has_alpha()`.
- `Gimp.Layer.get_by_id(bad)` returns `None` (unlike `Gimp.Image.get_by_id`).
- `Gimp.Selection.bounds(image)` returns **`(ok, non_empty, x1, y1, x2, y2)`**; with no selection `non_empty` is False and the box is the whole image.
- Color → exact hex: `bytes(color.get_bytes(Babl.format("R'G'B'A u8")).get_data()).hex()` (needs `gi.require_version("Babl", "0.1")`); `#ffa500` round-trips to `ffa500ff`. `get_bytes` returns a `GLib.Bytes`, so call `.get_data()`.

## Files, selections, transforms, text

Verified on 3.2.6 (`verify_gimp_api.py` checks "Files", "Selections", "Transforms", "Text"; used by the protocol 9 tools):

- `Gimp.file_load(RunMode.NONINTERACTIVE, Gio.File.new_for_path(p))` returns **no image and no error** for a missing file: check `Path.is_file()` first. A damaged file (garbage bytes in an `.xcf`) also gives `None`, no exception: check the result too (`load_snapshot` does). A loaded PNG has one layer and a name like `"[start] (imported)"`.
- `Gimp.file_save(RunMode.NONINTERACTIVE, image, file, None)` merges the visible layers into the file (format from the extension) and returns **False**, not an error, for an unknown extension.
- `image.select_rectangle/select_ellipse(Gimp.ChannelOps.X, x, y, w, h)`, `Gimp.Selection.all/none/invert(image)`. `image.select_color(op, drawable, Gegl.Color)` = every pixel of that color; `image.select_contiguous_color(op, drawable, x, y)` = the connected area. Both read `context_set_sample_threshold_int(0–255)` and `context_set_sample_merged(bool)`.
- Crop a layer: `Gimp.Layer.resize(layer, w, h, old_x - x, old_y - y)` puts the box's top-left at x, y. **On a text layer `layer.resize` is `TextLayer.resize(w, h)`** (the text box, 2 arguments), so call it through `Gimp.Layer` (guard in `test_gimp_traps.py`).
- `layer.scale(w, h, True)` (local origin) keeps the layer's **center**: put the offsets back to keep the top-left.
- `layer.transform_rotate(radians, True, 0, 0)` with `context_set_transform_resize(TransformResize.ADJUST)` grows the layer to fit; positive radians = clockwise on screen; returns the same layer (same id). `layer.transform_flip_simple(OrientationType.X, True, 0.0)`.
- `image.resize(w, h, offset_x, offset_y)` changes the canvas only: layers move by the offset and keep their size.
- `Gimp.Font.get_by_name("No such")` returns **None**; `Gimp.fonts_get_list(word)` finds close names. `Gimp.TextLayer.new(image, text, font, size, Gimp.Unit.pixel())` then `insert_layer`; `set_color(Gegl.Color)`, `set_justification(TextJustification.X)`, `resize(w, h)` = fixed box (text wraps).

## Fill, erase and see-through paint

Verified on 3.2.6 (`verify_gimp_api.py` check "Fill"; used by `fill`, `draw_shape`, `create_canvas`):

- `drawable.edit_fill(Gimp.FillType.FOREGROUND)` fills the selection, or the whole drawable when nothing is selected.
- **A color's alpha is ignored when painting**: `#ff000080` fills and strokes solid red, even on an RGBA layer. The see-through amount is `Gimp.context_set_opacity(0-100)` (50 gives alpha `80`); `context_pop` restores it. Read a color's alpha with `Gegl.Color.get_rgba()[3]` (0-1).
- `layer.fill(FillType.FOREGROUND)` ignores the opacity completely: use `edit_fill` when opacity matters.
- `drawable.edit_clear()` on a layer **without alpha** paints the background color; call `layer.add_alpha()` first to erase to transparent.

## Layers and gradients

Verified on 3.2.6 (`verify_gimp_api.py` checks "Layers" and "Gradient"; used by the protocol 11 tools):

- `image.get_item_position(layer)` = its index in its group or the image (0 = top). `image.insert_layer(new, parent, position)` at that index puts `new` right above; `image.reorder_item(layer, parent, position)` moves it.
- `layer.copy()` is named `"<name> copy"`; insert it at the original's position to put it right above.
- `image.merge_down(layer, Gimp.MergeType.EXPAND_AS_NECESSARY)` on the **bottom** layer returns **None with no Python error** (GIMP only prints "Execution error" to its console): check first. The result is a new layer (new id) with the lower layer's name, in normal mode at 100% opacity.
- `Gimp.context_set_paint_mode(Gimp.LayerMode.X)` is the paint blend mode; `context_pop` restores it. Layer mode names: `layer.get_mode().value_nick` (`"softlight"`, `"darken-only"`, `"hsv-hue"`...); map back by iterating the enum: `{m.value_nick: m for m in Gimp.LayerMode}` (`__enum_values__` is deprecated in PyGObject 3.58).
- Gradients with our own colors: `g = Gimp.Gradient.new(name)`, `g.segment_range_split_uniform(0, 0, n)`, `g.segment_set_left_color(i, Gegl.Color)` / `segment_set_right_color`, `Gimp.context_set_gradient(g)`, then `drawable.edit_gradient_fill(Gimp.GradientType.X, offset, supersample, max_depth, threshold, dither, x1, y1, x2, y2)` (drawable coordinates; follows the selection), then `g.delete()` (a new gradient is a saved resource). Gradients **keep** the colors' alpha (unlike fills). 11 shapes: `Gimp.GradientType` nicks `linear`, `bilinear`, `radial`, `square`, `conical-symmetric`, `conical-asymmetric`, `shapeburst-angular`, `shapeburst-spherical`, `shapeburst-dimpled`, `spiral-clockwise`, `spiral-anticlockwise`.

## Color adjustments and filter settings

Verified on 3.2.6 (`verify_gimp_api.py` checks "Adjustments" and "Filters"; used by the protocol 12 tools):

- **Most `Gimp.Drawable` color methods are deprecated in 3.2** (they still work but warn): `brightness_contrast`, `hue_saturation`, `levels`, `curves_spline`, `shadows_highlights`, `color_balance`, `colorize_hsl`, `desaturate`, `invert`, `posterize`, `threshold`. Not deprecated: `levels_stretch()`, `equalize(mask_only)`. Their PDB procedures aren't marked; only the Python methods warn, and only once per place (so one warning can hide others: turn them into errors with `warnings.simplefilter("error", DeprecationWarning)` to see them all).
- The replacement is GIMP's own color filter through `DrawableFilter` + `merge_filter`. Each gave **exactly** the same pixels as the old method on a colorful test strip (difference 0), with these settings and scales:
  - `gimp:brightness-contrast`: `brightness`, `contrast` (-1..1).
  - `gimp:hue-saturation`: `range` (`Gimp.HueRange.ALL`), `hue` (-1..1 = -180..180 degrees), `saturation`, `lightness` (-1..1), `overlap`.
  - `gimp:levels`: `trc` **`Gimp.TRCType.LINEAR`** (what `levels()` used; non-linear differs by up to 123), `channel`, `low-input`, `high-input`, `clamp-input`, `gamma` (0.1..10), `low-output`, `high-output`, `clamp-output`.
  - `gimp:curves`: `channel`, `trc` **`NON_LINEAR`** (what `curves_spline` used), `curve` = a `Gimp.Curve` (`Gimp.Curve.new()` starts with no points; `add_point(x, y)`, 0..1).
  - `gegl:shadows-highlights` (there is no `gimp:` one): same names and scales as the method; its defaults equal the method's usual values (whitepoint 0, radius 100, compress 50, color correction 100/50).
  - `gimp:color-balance`: `range` (`Gimp.TransferMode.MIDTONES`), `preserve-luminosity`, `cyan-red`, `magenta-green`, `yellow-blue` (-1..1).
  - `gimp:colorize`: tints with its **`color`** setting: `c = Gegl.Color.new("#000000"); c.set_hsla(hue / 360, saturation / 100, 0.5, 1.0)`. Setting only its `hue`/`saturation` settings gives other colors (difference 29).
  - `gimp:desaturate`: `mode` (`Gimp.DesaturateMode.LUMINANCE`). `gegl:invert-gamma` = `invert(False)`. `gimp:posterize`: `levels` (2-256). `gimp:threshold`: `channel`, `low`, `high` (0..1).
- **A plug-in must call `Gegl.init(None)`** before `Gegl.Operation.list_properties(op)`: without it the list is empty (batch scripts that call it themselves won't show this). `DrawableFilter` works either way (GIMP's core runs it).
- `Gegl.Operation.list_properties("gegl:op")` gives pspecs: `spec.name`, `spec.value_type.name` (`gdouble`, `gint`, `guint`, `gboolean`, `GeglColor`, or an enum type), `spec.minimum`/`maximum` (about +-1.8e308 = no limit), `spec.default_value`, `spec.get_blurb()` (may be None: fall back to `get_nick()`). Enum choices: `[v.value_nick for v in spec.enum_class]`.
- `config.set_property(name, value)` takes an enum setting by its nick (`"triangle"`) and a color as `Gegl.Color`. `merge_filter` bakes the filter in (no filters left on the layer) and only changes the selected area. `gegl:dropshadow` grows the layer to fit the shadow.

## Edges of tileable textures ("abyss")

Verified on 3.2.6 (`verify_gimp_api.py` check "Edges"; groundwork for the Textures tools). A filter that reads neighbouring pixels needs something beyond the layer's edge; GEGL calls that the **abyss** (`Gegl.AbyssPolicy`: `none`, `clamp`, `loop`, `black`, `white`). A tileable texture needs `loop` (the right edge sees the left edge), or a seam appears where copies meet.

- Measure: `seam_ratio(layer)` in the verify script = the jump from the last column to the first (last row to first) / the average jump between neighbours inside. Per-pixel noise (tiles cleanly by nature) scores about 1.2; a seam scores 3 and up.
- Read a whole layer at once: `layer.get_buffer().get(Gegl.Rectangle.new(x, y, w, h), 1.0, "R'G'B'A u8", Gegl.AbyssPolicy.NONE)` returns `bytes` (layer coordinates).
- **`gegl:gaussian-blur` can't wrap**: its `abyss-policy` offers only `none`, `clamp`, `black`, `white` (seam ratio 8-11). Of our 19 filters only `gegl:ripple` has a `loop` setting (`abyss-policy: "loop"` gives 1.2; its `tileable` switch alone gives 0: the edge columns come out identical). The rest have no edge setting; blur, motion blur, pixelize, edge-sobel and oilify measurably seam.
- **The 3x3 tile trick makes a filter wrap** (`wrapped_filter`, in the bridge and the verify script): a GEGL graph `gegl:buffer-source` (buffer = `layer.get_buffer()`) -> `gegl:tile` -> **`gegl:crop` to (-w, -h, 3w, 3h)** (the layer with one copy on every side) -> the filter -> `gegl:crop` (0, 0, w, h) -> `gegl:write-buffer` (buffer = `layer.get_shadow_buffer()`); `sink.process()`, `shadow.flush()`, `layer.merge_shadow(True)`, `layer.update(0, 0, w, h)`. This is how GIMP's own C plug-ins (blinds, checkerboard, compose...) change pixels; `merge_shadow` applies the selection and the undo step. Node settings take the same values as `DrawableFilter` (choice names, `Gegl.Color`).
- **Trap (step 43 got it wrong): without the 3x3 crop** (endless input) gaussian-blur, unsharp-mask, cartoon, dropshadow, vignette, whirl-pinch and motion-blur-zoom silently **change nothing**; untouched noise has no seam, so a seam-only check passed. Now the verify check also requires that the pixels changed and that the middle equals the normal filter, and `test_gimp_traps.py` fails on any `gegl:tile` without two `gegl:crop`s.
- With the 3x3 crop: blur, motion-blur-linear, unsharp-mask, noise-rgb, noise-spread, emboss, edge-sobel, ripple, oilify, softglow, cartoon wrap (seam 1.0-1.3) and the middle equals `DrawableFilter`'s exactly (cartoon within 6/255); also in 16-bit and 32-bit linear (difference < 0.00002) and gray. **Centered filters** (motion-blur-zoom, waves, whirl-pinch, lens-distortion, vignette) work around the middle of what they get: on the 3x3 sheet that's a different, 3x bigger effect (middle differs by 120-160), so `apply_filter` refuses `wrap_edges` for them. pixelize and mosaic place blocks from the corner: they tile only if the block size divides the layer size. Selection kept (outside pixels byte-identical, inside changed); same layer id; a 2048 px blur took 0.2 s (GEGL computes only what the middle needs). GEGL's 258 operations have no general wrap (only ripple has `loop`).
- Generators (as `DrawableFilter`s on an empty layer): **`gegl:noise-solid` with `tileable: true` tiles only if `width`/`height` are set to the layer size** (1.1; without them it wraps at its default size: 63). `gegl:perlin-noise`, `simplex-noise`, `cell-noise`, `plasma` have no tile setting and seam (5-11). `gegl:sinus` measured 1.3 with or without `tiling`.
- **`gegl:tile-seamless`** (no settings) blends a texture's edges: perlin 5.0 -> 1.7, simplex 11.5 -> 2.5, plasma 10.2 -> 1.7, cells 9.1 -> 1.6. Much better, not perfect.
- **Tile Seamless as GIMP does it** (verify check "Make seamless"; used by `make_seamless`): Filters > Map > Tile Seamless is exactly `gegl:tile-seamless` (no settings). With a selection it changes **only the selected part** and the layer still seams (4.0); `make_seamless` clears the selection, runs it, and restores the selection. Running it twice gives the same score. Transparent areas are fine (the edges come from the copy shifted by half). On a text layer it merges and the layer stays a text layer (editing the text later would rebuild it without the change). It blends the edges with the middle: busy textures come out clean (contrast drops a little), big shapes and strong gradients show half-shapes and dark "pinch" points.
- GIMP's own ways to show copies, both change the image: `plug-in-tile` (Filters > Map > Tile: `new-width`, `new-height`, `new-image`) and `plug-in-small-tiles` (Small Tiles: `num-tiles`). `get_preview(tiles=...)` shows copies with Pillow instead and leaves the image alone.
- `layer.offset(True, Gimp.OffsetType.WRAP_AROUND, color, dx, dy)` (not deprecated) shifts with wrap-around: by half the size it moves a seam from the edges into the middle (edges then 0.87), where it can be seen and painted over (GIMP's Layer > Transform > Offset).
- **Some GEGL operations are hidden from `DrawableFilter`**: `Gimp.DrawableFilter.new(layer, "gegl:linear-gradient", ...)` raises `TypeError: constructor returned NULL` (GIMP prints "The filter is hidden"). Check a new operation before relying on it.

## Generators, patterns and normal maps (what the texture tools do)

Verified on 3.2.6 (`verify_gimp_api.py` checks "Generators", "Pattern fill", "Map set"; probes for steps 45-47).

- Generators run as `DrawableFilter`s and paint over the layer (or the selection). `gegl:plasma`, `gegl:sinus` and `gegl:noise-solid` render only their `width` x `height` (default 1024 x 768): **set them to the layer size**, or a bigger layer stays partly empty and `noise-solid` tiles at the wrong size.
- Tiling: `noise-solid` (`tileable`), `sinus` (`tiling`, with the size set) and `maze` (`tileable`) tile by themselves; perlin, simplex, cell-noise and plasma need `gegl:tile-seamless` (seam ~1.4-1.6 after). Checkerboard repeats every 2 cells, grid and maze every cell: they tile only when that divides the layer size. The seam ratio means little on hard-edged patterns (checkerboard scores 21 while tiling perfectly): look at a tiled copy instead.
- Recolor by brightness = GIMP's Colors > Map > Gradient Map: `plug-in-gradmap` (arguments run-mode, image, drawables) with the context gradient. There is no `gegl:gradient-map`. A list argument needs `config.set_core_object_array("drawables", [layer])` (`set_property` raises TypeError). Follows the selection; status `SUCCESS`.
- Patterns: `Gimp.Pattern.get_by_name(name)` (None if unknown), `Gimp.patterns_get_list(filter)`, `pattern.get_info()` -> (ok, width, height, bpp). 58 built in, mostly 45-160 px (20 are powers of two). `Gimp.context_set_pattern(p)` + `layer.edit_fill(Gimp.FillType.PATTERN)`: the pattern starts at the **layer's** top-left corner (not the image's) and keeps its grid inside a selection. Most patterns tile by themselves (Bricks, Wood ~1.2-1.7); Pine doesn't (4).
- `gegl:normal-map` (Filters > Generic > Normal Map): settings scale (default 10), x/y-component, flip-x, flip-y, full-z, tileable. Its default is **DirectX style** (a bump's top edge dark green, y 87); `flip-y: true` gives OpenGL style (top edge light green), which Blender expects. `tileable: true` keeps a seamless height seamless (seam 0.7).
- One hidden layer saves fine through a temporary image (`Gimp.Layer.new_from_drawable` + `set_visible(True)` + `Gimp.file_save`), as the one-layer preview does.

## Vector layers and SVG export

Verified on 3.2.6 (`verify_gimp_api.py` checks "Vector shapes" and "SVG export", probes for step 48, and end to end through the bridge; used by `draw_shape(vector=true)` and `export_image(.svg)`).

```python
path = Gimp.Path.new(image, "sun")
image.insert_path(path, None, 0)
path.bezier_stroke_new_ellipse(cx, cy, rx, ry, 0.0)  # or stroke_new_from_points(...)
layer = Gimp.VectorLayer.new(image, path)  # named after the path
image.insert_layer(layer, None, 0)
layer.set_enable_fill(True)
layer.set_fill_color(Gegl.Color.new("#ff6600"))
layer.set_enable_stroke(True)
layer.set_stroke_color(Gegl.Color.new("#222222"))
layer.set_stroke_width(12.0)  # pixels by default
layer.refresh()  # REQUIRED after a width change (see below)
```

- Also: `set_stroke_dash_pattern([4.0, 2.0])`, cap/join style, miter limit. A new layer starts with a white fill and a 6 px black outline. The path stays in the image's Paths (the layer's `get_path()`); moving it updates the layer.
- **Trap: the layer doesn't grow for a wider outline until `refresh()`**: a 10 px outline left it 96 px wide instead of 100, so the outline's outer half was cut off. Colors redraw by themselves. Guard: `test_vector_outline_width_is_followed_by_refresh`.
- The layer is only as big as the shape plus its outline, not the canvas. Outlines are centered on the path: move the path in by half the width to keep a box shape inside its box.
- **A see-through color comes out solid** (alpha ignored, like paint); fade with layer opacity instead (`set_opacity` keeps it a vector layer).
- **Scaling keeps it sharp**: `image.scale` x4 redraws the shape (2 soft pixels across an edge, against 24 for the same circle in pixels); `layer.scale` too. **The outline width is not scaled**: after a 2x image scale a 12 px outline is still 12 px (matters for size variants).
- **Painting turns it into pixels** without asking: `edit_fill`, `edit_stroke_item` and `merge_filter` set `is_rasterized()` True (paint outside the layer changes nothing and doesn't). `restore()` makes it a vector again; `rasterize()` does it on purpose. Python type: `isinstance(layer, Gimp.VectorLayer)` (also from `Gimp.Layer.get_by_id`).
- Saved as a vector layer in .xcf and loaded back as one; `Gimp.Layer.new_from_drawable` copies it as a vector layer (one-layer preview and export work).
- **SVG export** (`file-svg-export`, new in 3.2; `Gimp.file_save` with a `.svg` name uses it): vector layers become `<path>` with fill, stroke, width, dashes; text layers become `<text>` (the font name is swapped: "Sans-serif" came out as Verdana); pixel layers are embedded as base64 PNG `<image>`s. A rasterized vector layer is embedded as a picture. No stray images left behind. Options: `title`, `raster-export-format` (default png).
- The older `gimp-image-export-path-to-file` / `-to-string` (image, file, path or None = all) save only the path outlines: black, 1 px, no fill colors.
- `.ico` export works through `Gimp.file_save`, but it left a palette named "ICO" behind (step 49 will check several sizes in one file).

## Palettes

Probed on 3.2.6 (for the palette step):

- `Gimp.Palette.new(name)` saves a `.gpl` file at once in the user's `palettes` folder (name with dashes, e.g. `probe-brand-2.gpl`) and it shows in GIMP's Palettes panel; `delete()` removes the file. `add_entry(name, Gegl.Color)` returns `(True, index)`; `get_colors()`, `get_entry_name(i)`, `set_entry_color`, `get_by_name`, `is_editable()`. No `get_file`.
- `Gimp.context_set_palette(p)`; `gimp-palette-export-css` / `-text` / `-python` exist; `plug-in-palettemap` maps colors through the palette by brightness; an RGB image has no palette (`image.get_palette()` is None; only indexed images do).
- `get_entry_name(i)` returns `(ok, name)`; `Gimp.palettes_get_list(filter)` only finds names **containing** the text (a typo finds nothing: the bridge adds `difflib.get_close_matches`). GIMP's bundled palettes are not editable (`is_editable()` False).

Verified (verify script "Palette snap", steps 49-50):

- **Picking a logo's colors:** count exact colors (GIMP's Palettes > Import from image does this). Indexed mode's "optimum palette" shifts the colors and adds edge blends, so it is not used for picking. Shrink big images with interpolation `NONE` first, so no new blend colors appear.
- **Nearest color, GIMP's way:** a 1x1 RGB image with that pixel, `convert_indexed(NONE, CUSTOM, 0, False, False, palette_name)`, read the pixel. It differs from plain RGB distance (`#888888` -> white with ink `#222222`/paper `#ffffff`).
- **Snap pixels, soft edges kept:** an indexed image has on/off transparency only. On a copy: `create_mask(Gimp.AddMaskType.ALPHA_TRANSFER)` + `add_mask` -> `convert_indexed(..., remove_unused=True, palette)` -> `convert_rgb()` -> `remove_mask(Gimp.MaskApplyMode.APPLY)`. Text layers survive the conversion; vector layers are turned into pixels (so the bridge recolors those with their own setters instead).
- **Writing a result back into the same layer:** a GEGL graph `gegl:buffer-source` (the copy's buffer) -> `gegl:write-buffer` into `layer.get_shadow_buffer()`, `process()`, `flush()`, `layer.merge_shadow(True)`, `layer.update(...)`. Same layer id, one undo step, only inside the selection (needs `Gegl.init(None)`, which the bridge does).
- **Text:** `TextLayer.set_color(Gegl.Color)` recolors and it stays text.

## Size variants and favicons

Verified (verify script "Variants", step 49):

- `image.duplicate()` + `scale(w, h)` leaves the original alone and uses the interpolation from Preferences (GIMP's default is cubic). Vector shapes stay sharp but **outline widths don't scale** (12 px stays 12 px; on a 48 px icon it covered the whole shape): set `set_stroke_width(old * factor)` + `refresh()` on the copy.
- Square icon: `Gimp.Image.resize(image, size, size, 0, top)` centers it (an image's resize takes offsets), then `merge_visible_layers(CLIP_TO_IMAGE)` (None when nothing is visible), `add_alpha()` if needed, `resize_to_image_size()`.
- `.ico`: one image with one layer per size (16, 32, 48) saves as one file holding every size (header count = 3). With alpha, no stray "ICO" palette is left behind (without alpha GIMP makes one).

## Procedure database (search_procedures, call_procedure)

Probed headless on 3.2.6 before step 51:

- `Gimp.get_pdb().query_procedures(name, blurb, help, help_original, authors, copyright, date, proc_type)`: 8 regexes, returns names; all of them (`".*"` x 8) gives **1,031** in 3 ms (734 `gimp-*`, 173 `file-*`, 68 `plug-in-*`, 43 `script-fu-*`). `(?i)` works for case-insensitive search. "emboss" finds nothing, "drop shadow" (blurb) finds `script-fu-drop-shadow`.
- **GEGL filters aren't procedures** in 3.2: `plug-in-gauss`, `plug-in-emboss` are gone (`apply_filter` / `describe_filter` cover GEGL).
- Describing: `proc.get_blurb()`, `get_proc_type().value_nick` (internal/plugin/temporary), `get_menu_paths()`, `get_image_types()`, `get_arguments()` / `get_return_values()` (GParamSpecs: `name`, `get_blurb()`, `get_default_value()`, `minimum`/`maximum`, `value_type`). Script-Fu argument names can be unhelpful (`adjustment`, `adjustment-2`, ...): the blurb says what they are.
- Argument kinds across the PDB: ~90; most common double, int, image, run-mode, boolean, string, file, `GimpCoreObjectArray` (drawable lists: `config.set_core_object_array(name, [layer])`; a plain list raises TypeError), drawable, export options, colors, resources (gradient, palette, brush, font, pattern), enums.
- Enums: a name string works (`set_property("operation", "replace")`), but **an out-of-range number (99) is silently ignored** with only a GLib warning: the old value stays. A wrong type (`"abc"` for a double) raises TypeError.
- `proc.run(config)` returns a ValueArray; `index(0)` is the `Gimp.PDBStatusType` (execution-error 0, calling-error 1, pass-through 2, success 3, cancel 4). A lookup that finds nothing (`gimp-image-get-layer-by-name`, unknown name) still returns success with an empty value.

Found while building `search_procedures` (step 53):

- **Never build enums from `spec.enum_class` in bulk.** Describing every procedure's arguments that way crashed the plug-in after a few hundred enums (memory damage: a later enum was called `'__gtype__'` / `'__info__'`, then the process died). Take the enum from the type library instead: `getattr(Gimp, "ImageType")` for `GimpImageType` (all 53 PDB enum types are in Gimp's library, `GeglDistanceMetric` in Gegl's). Bridge: `enum_type(spec)`; guard: only it reads `.enum_class`.
- Text choices (`Gimp.ParamChoice`, value type `gchararray`, e.g. PNG's `format`): names via `Gimp.param_spec_choice_get_choice(spec).list_nicks()`, default via `spec.default_value` (`"auto"`).
- Menu paths look like `<Image>/Filters/Light and Shadow/[Shadow]`: `[Shadow]` is a section inside the menu, not a submenu; the item's own label is `get_menu_label()` (with `_` mnemonics and `...`).
- Deprecated procedures say so only in their blurb/help text ("deprecated").
- File export procedures take a `GimpExportOptions` argument (leave it at its default).

Found while building `call_procedure` (step 54):

- **Out-of-range numbers are ignored**: `config.set_property("opacity", 500.0)` only prints a GLib warning and leaves the default (0.0). Check ranges (`spec.minimum`/`maximum`) before setting.
- Run-mode arguments default to NONINTERACTIVE (1): no dialogs even when it's left out.
- **Number lists in**: `holder = GObject.Value(Gimp.DoubleArray); Gimp.value_set_double_array(holder, [..]); config.set_property(name, holder.get_boxed())` (a plain list or the GValue itself raises TypeError). Same with `Int32Array` / `value_set_int32_array`.
- **Number lists out**: `result.index(i)` gives a `Gimp.DoubleArray` whose `.get_values()` raises TypeError; read it with `Gimp.value_get_double_array(GObject.Value(Gimp.DoubleArray, array))`.
- **Object lists out** (`GimpCoreObjectArray`, e.g. `gimp-image-get-layers`): `result.index(i)` raises AttributeError; use `result.get_core_object_array(i)`.
- A failed call returns status CALLING_ERROR / EXECUTION_ERROR with GIMP's message at `index(1)` (e.g. "called with value ... for argument 'image' ... out of range").
- **File exports replace existing files silently** (`file-png-export`).
- Units: `Gimp.Unit.pixel()/inch()/mm()/point()/pica()/percent()`, names "pixels", "inches", "millimeters", "points", "picas", "percent".
- Pyright sees `Gimp.*` classes as Unknown: `isinstance(value, Gimp.Image)` doesn't narrow an `object`.

## Undo: none a plug-in can call

The PDB's 7 undo procedures only manage history: `gimp-image-undo-group-start/-end`, `-enable/-disable`, `-freeze/-thaw`, `-is-enabled` (same as the `Gimp.Image.undo_*` methods). No procedure undoes or redoes, and plug-ins can't run menu actions. Going back is done with checkpoints (below).

## Checkpoints (what `checkpoint` / `restore` do)

Verify check "Checkpoints":

- **Saving the image itself as XCF marks it saved and renames it** to the snapshot file (`is_dirty()` False, `get_file()` the .xcf). So save `image.duplicate()` and delete the copy (`save_snapshot`). The duplicate is the newest open image until it's deleted.
- `duplicate()` renames vector layers' paths to `"<name> copy"` (plain paths keep their names): give them their names back in the copy before saving.
- XCF keeps vector layers, text layers, groups, opacity, visibility, masks, paths, the selection and the selected layers. A 2048x2048 noise layer: 0.02 s to save (11.8 MB), 0.05 s to load.
- **Restore in place** (`restore_from`), inside one undo group: remove the layers and paths, `convert_rgb()` / `convert_grayscale()` and `convert_precision()` back if they changed (an indexed checkpoint is refused if the image isn't indexed any more), `resize` to the snapshot size, then `Gimp.Layer.new_from_drawable(layer, image)` + `insert_layer` per top-level layer (groups bring children, masks, modes and offsets come along). Same image id and window; the layers get new ids.
- Copied layers get `" copy"` added to their names (top level only), and a copied vector layer brings its path, also named `"<name> copy"`: rename both back.
- Other paths can't be copied between images: `snapshot.export_path_to_string(path)` -> `image.import_paths_from_string(svg, len(svg.encode()), False, False)` (each goes on top, so import bottom first).
- **An XCF reloads a `Y u8` selection's bytes labelled `Y' u8`**, so a GEGL copy "converts" and darkens soft edges (52 became 9). Copy the bytes as they are: `buffer.get(rect, 1.0, <source format name>, ...)` -> the target selection's shadow buffer `.set(rect, <target format name>, data)`, `flush()`, `merge_shadow(True)` (`Babl.get_name(drawable.get_format())`). Clear the target selection first.
- `image.set_selected_layers([...])` takes the copies of the snapshot's `get_selected_layers()`.

## Cleanup

`image.delete()` frees an image that has no display (always do this for temporary images).

## Long-running plug-in with a socket

Verified with the bridge plug-in. Same pattern as GIMP's own Script-Fu Server:

- The procedure's run function simply **doesn't return** until it's told to stop.
- Inside, a blocking `select.select([listener, *clients], [], [])` loop sleeps until a socket has data, then handles it on the same thread. GIMP calls (`Gimp.version()`, `Gimp.get_images()`) work from there.
- This blocks only the plug-in's process; GIMP's window stays usable, and quitting GIMP while it runs is clean (tested in the GUI).
- No GLib main loop needed (that's only for plug-ins with their own dialogs). `GLib.io_add_watch` is avoided: unreliable for sockets on Windows.
- `socket.create_server(("127.0.0.1", port))` raises `OSError` if the port is taken (e.g. bridge already running).
- `Gimp.message(...)` shows a message in GIMP (in batch mode it prints as a warning).

Run a procedure from batch mode (e.g. to test the bridge headless):

```python
p = Gimp.get_pdb().lookup_procedure("python-fu-mcp-start-bridge")
c = p.create_config()
c.set_property("run-mode", Gimp.RunMode.NONINTERACTIVE)
p.run(c)
```

## Running code headless (batch mode)

```powershell
& "$env:LOCALAPPDATA\Programs\GIMP 3\bin\gimp-console-3.exe" -i `
    --batch-interpreter=python-fu-eval `
    -b "import runpy; runpy.run_path(r'C:\full\path\script.py', run_name='__main__')" `
    --quit
```

`print()` output shows in the terminal.

### A test bridge on port 10009 (end-to-end tests without touching the owner's GIMP)

The owner's GUI GIMP may already have a bridge on 10008. For real runs (server or gimp-agent against GIMP), start a second, headless GIMP with its own settings folder and a bridge on 10009:

1. Make an empty folder (e.g. in the scratchpad), and in it `plug-ins/gimp_mcp_bridge/`: a copy of the repo's whole plug-in folder (`gimp_mcp_bridge.py` and the `mcp_bridge/` package, without `__pycache__`), with `PORT = 10009` in `mcp_bridge/common.py`. GIMP fills in the rest (gimprc etc.) on first start. Re-copy after bridge code changes.
2. A start script, e.g. `start_bridge.py`:
   ```python
   import gi

   gi.require_version("Gimp", "3.0")
   from gi.repository import Gimp

   proc = Gimp.get_pdb().lookup_procedure("python-fu-mcp-start-bridge")
   config = proc.create_config()
   config.set_property("run-mode", Gimp.RunMode.NONINTERACTIVE)
   proc.run(config)
   ```
3. Start it in the background with `GIMP3_DIRECTORY` set to the folder, then the batch command above with that script. It blocks while the bridge runs; the first start takes a while (GIMP registers plug-ins).
4. Wait until `GIMP_MCP_PORT=10009 uv run python experiments/ping_bridge.py ping` answers, then run things with `GIMP_MCP_PORT=10009` (and `GIMP_MCP_ACTIVITY_LOG` pointing at a scratch file to keep the real log clean).
5. Stop with `GIMP_MCP_PORT=10009 uv run python experiments/ping_bridge.py stop`; ping first to be sure it's the test bridge. Never stop 10008.

Headless GIMP has no screen: `Gimp.Display.new` raises `TypeError` (see Windows above).

## Running code sent to the bridge (`execute_python`)

Verified headless on 3.2.6 through the bridge:

- `exec()` on the bridge's `select()` thread can call the full API (create image, layers, selection, fill, export).
- `Gegl.Color.new("red")` works inside the plug-in without calling `Gegl.init` (GIMP has already set GEGL up).
- `Gimp.displays_flush()` is harmless in batch mode, where there are no displays.
- `Gimp.Display.new(image)` opens the image in a new window (verified in the GUI); GIMP stays responsive.
- An image created without a display shows up at quit as "a stray image seems to have been left around"; call `image.delete()` when done with temporary images.

## When plug-in changes take effect

Verified in the GUI (GIMP open since before the edit; the new `ping` fields appeared after Start Bridge):

- Every plug-in run is a fresh Python process that rereads the `.py` file, so **code changes apply on the next run** (for the bridge: `stop`, then Start Bridge).
- GIMP caches **registration** at startup (procedure names, menu entries, arguments from `do_query_procedures` / `do_create_procedure`). Changing those needs a GIMP restart.
- A plug-in can import its own modules: GIMP's Python puts the plug-in's folder first on `sys.path` (`sys.flags.safe_path` is off), so `import mcp_bridge` finds the package beside `gimp_mcp_bridge.py`. GIMP only runs the `.py` named like the folder; the package folder inside caused no startup warning (verified on 3.2.6, headless).

## Autostart at GIMP launch (`PERSISTENT` procedures)

Verified headless on 3.2.6 with a probe plug-in that ran the real `BridgeServer`:

- GIMP 3 automatically starts every procedure of type **`Gimp.PDBProcType.PERSISTENT` with no arguments** at launch (GIMP 2 called these "extensions"; there is no `EXTENSION` type in 3.x). Script-Fu's server starts the same way.
- The run function must call **`procedure.persistent_ready()`** first. GIMP's startup waits for it; never calling it locks GIMP up.
- After that it may block forever (e.g. a `select()` loop). GIMP calls (`Gimp.Image.new`, `Gimp.get_images`) work from it.
- On quit, GIMP terminates the process (a `finally:` block does not run); the OS frees the port.
- GIMP has no setting to disable one: if it's installed, it starts. "Optional" must be done by the procedure itself (check a setting, return early).
- Adding one is a registration change, so it needs a GIMP restart.
- Python names in 3.2.6: `Gimp.PDBProcType` = `INTERNAL, PERSISTENT, PLUGIN, TEMPORARY`; `Gimp.Procedure.persistent_ready`; `Gimp.PlugIn.persistent_enable` / `persistent_process` (only needed to serve temporary procedures).

Testing tip: the owner's GUI GIMP often has the bridge running on 10008, so headless tests must not assume that port is free. Check it first (`Get-NetTCPConnection -LocalPort 10008 -State Listen`), and for plug-in tests use a copy of the plug-in on another port (e.g. 10009). Also: set `GIMP3_DIRECTORY` to a throwaway folder before launching `gimp-console-3.exe` to run GIMP with a separate user config (own `plug-ins\` folder), leaving the real preferences untouched.
