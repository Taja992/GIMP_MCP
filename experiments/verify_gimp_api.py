r"""Check that the GIMP 3.2 API calls our tools will rely on work as expected.

Runs *inside* GIMP, headless (no window), using GIMP's batch mode.
From the repo root in PowerShell:

    & "$env:LOCALAPPDATA\Programs\GIMP 3\bin\gimp-console-3.exe" -i `
        --batch-interpreter=python-fu-eval `
        -b "import runpy; runpy.run_path(r'$PWD\experiments\verify_gimp_api.py', run_name='__main__')" `
        --quit

Prints PASS/FAIL for each check and writes experiments/out/verify_result.png
(a blurred red square on white).
"""

import traceback
from collections.abc import Callable
from pathlib import Path

import gi

# Pick the API versions *before* importing them.
gi.require_version("Gimp", "3.0")
gi.require_version("Gegl", "0.4")
from gi.repository import Gegl, Gimp, Gio  # noqa: E402  (must follow require_version)

OUT_DIR = Path(__file__).resolve().parent / "out"
SIZE = 256

# GEGL operations that later tools plan to use (filters, texture generators).
WANTED_GEGL_OPS = [
    "gegl:gaussian-blur",
    "gegl:tile-seamless",
    "gegl:normal-map",
    "gegl:perlin-noise",
    "gegl:simplex-noise",
    "gegl:cell-noise",
    "gegl:plasma",
]


def make_image() -> tuple[Gimp.Image, Gimp.Layer]:
    """Create a white RGB image with one layer, using the direct object API."""
    image = Gimp.Image.new(SIZE, SIZE, Gimp.ImageBaseType.RGB)
    layer = Gimp.Layer.new(
        image, "Background", SIZE, SIZE, Gimp.ImageType.RGB_IMAGE, 100.0, Gimp.LayerMode.NORMAL
    )
    image.insert_layer(layer, None, 0)
    layer.fill(Gimp.FillType.WHITE)
    return image, layer


def fill_square_via_pdb(image: Gimp.Image, layer: Gimp.Layer) -> str:
    """Fill a red square using the generic PDB pattern: look up, configure, run."""
    image.select_rectangle(Gimp.ChannelOps.REPLACE, 64, 64, 128, 128)
    Gimp.context_set_foreground(Gegl.Color.new("red"))

    procedure = Gimp.get_pdb().lookup_procedure("gimp-drawable-edit-fill")
    if procedure is None:
        raise RuntimeError("procedure 'gimp-drawable-edit-fill' not found")
    config = procedure.create_config()
    config.set_property("drawable", layer)
    config.set_property("fill-type", Gimp.FillType.FOREGROUND)
    result = procedure.run(config)

    Gimp.Selection.none(image)
    status = result.index(0)  # first return value is always the status
    if status != Gimp.PDBStatusType.SUCCESS:
        raise RuntimeError(f"procedure returned {status}")
    return f"status {status.value_nick}"


def blur_via_gegl(layer: Gimp.Layer) -> str:
    """Apply a GEGL filter with DrawableFilter and bake it into the layer."""
    blur = Gimp.DrawableFilter.new(layer, "gegl:gaussian-blur", "Blur")
    config = blur.get_config()
    config.set_property("std-dev-x", 12.0)
    config.set_property("std-dev-y", 12.0)
    layer.merge_filter(blur)  # merge = apply permanently (append = keep it editable)
    return "gaussian blur merged"


def find_png_export() -> str:
    """Find PNG export's PDB name in 3.2 and list its argument names."""
    pdb = Gimp.get_pdb()
    for name in ("file-png-export", "file-png-save"):
        if pdb.procedure_exists(name):
            procedure = pdb.lookup_procedure(name)
            arguments = [spec.name for spec in procedure.get_arguments()]
            return f"{name}({', '.join(arguments)})"
    raise RuntimeError("no PNG export procedure found")


def export_png(image: Gimp.Image) -> str:
    """Export with Gimp.file_save, which picks the format from the file extension."""
    OUT_DIR.mkdir(exist_ok=True)
    path = OUT_DIR / "verify_result.png"
    file = Gio.File.new_for_path(str(path))
    if not Gimp.file_save(Gimp.RunMode.NONINTERACTIVE, image, file, None):
        raise RuntimeError("file_save returned False")
    return f"wrote {path}"


def check_gegl_ops() -> str:
    """Report which of the GEGL operations we plan to use are available."""
    missing = [op for op in WANTED_GEGL_OPS if not Gegl.has_operation(op)]
    if missing:
        raise RuntimeError(f"missing: {', '.join(missing)}")
    return f"all {len(WANTED_GEGL_OPS)} available"


def run_check(name: str, check: Callable[[], str]) -> bool:
    """Run one check, print PASS/FAIL, and keep going even if it crashes."""
    try:
        detail = check()
    except Exception:
        print(f"FAIL  {name}\n{traceback.format_exc()}")
        return False
    print(f"PASS  {name}: {detail}")
    return True


def main() -> None:
    """Run every check in order; later ones build on the image from earlier ones."""
    Gegl.init(None)
    image, layer = make_image()

    checks: list[tuple[str, Callable[[], str]]] = [
        ("PDB call", lambda: fill_square_via_pdb(image, layer)),
        ("GEGL filter", lambda: blur_via_gegl(layer)),
        ("PNG export name", find_png_export),
        ("Export to file", lambda: export_png(image)),
        ("GEGL operations", check_gegl_ops),
    ]
    results = [run_check(name, check) for name, check in checks]

    image.delete()
    print(f"\n{sum(results)}/{len(results)} checks passed")


if __name__ == "__main__":
    main()
