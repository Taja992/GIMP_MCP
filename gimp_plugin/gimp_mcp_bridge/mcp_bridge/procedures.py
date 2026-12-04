"""GIMP's procedure database: search_procedures, call_procedure."""

import contextlib
from collections.abc import Callable, Iterable
from typing import Any

import gi

from mcp_bridge.adjust import choice_names, describe_setting, setting_kind
from mcp_bridge.common import (
    ORIGINAL_COLOR_NEW,
    CommandError,
    JsonDict,
    color_to_hex,
    find_image,
    is_allowed_color,
    one_undo_step,
    read_flag,
    require_path,
)
from mcp_bridge.core import to_json_value

# Pick which versions of GIMP's libraries to load *before* importing them.
gi.require_version("Gimp", "3.0")
gi.require_version("Gegl", "0.4")
gi.require_version("Babl", "0.1")
from gi.repository import Gegl, Gimp, Gio, GObject  # noqa: E402  (after require_version)

# GIMP's procedure database (PDB): every script function GIMP and its plug-ins offer.
# Some are never shown (and call_procedure refuses them): code runners, consoles
# and servers would get around GIMP_MCP_ALLOW_PYTHON; gimp-quit ends GIMP; deleting an
# image or its window throws away unsaved work with no undo; the rest only open a
# window, a dialog or a browser, or reach outside GIMP (screen, scanner, mail).

HIDDEN_PROCEDURES = (
    "gimp-quit",
    "gimp-image-delete",
    "gimp-display-delete",
    "python-fu-eval",
    "python-fu-console",
    "plug-in-script-fu-eval",
    "plug-in-script-fu-console",
    "plug-in-script-fu-text-console",
    "plug-in-script-fu-server",
    "plug-in-web-browser",
    "plug-in-dbbrowser",
    "plug-in-gegl-filter-browser",
    "plug-in-plug-in-details",
    "plug-in-animationplay",
    "plug-in-busy-dialog",
    "plug-in-mail-image",
    "plug-in-screenshot",
    "file-print-gtk",
    "file-print-gtk-page-setup",
    "wia-acquire",
    # GIMP's settings and the user's own files (saved for the next start): gimprc-set
    # could even point plug-in-path at a script the model exported.
    "gimp-gimprc-set",  # preferences, written to gimprc
    "gimp-attach-parasite",  # global parasites, written to parasiterc
    "gimp-detach-parasite",
    "gimp-unit-new",  # written to unitrc
    "gimp-resource-delete",  # deletes the user's own brush/palette/... files
    "gimp-resource-rename",
)
# extension-*: GIMP's background services (Script-Fu, help); python-fu-mcp-*: this bridge.
HIDDEN_PREFIXES = ("extension-", "gimp-help", "gimp-online-", "python-fu-mcp-")
HIDDEN_SUFFIXES = ("-popup",)  # resource chooser dialogs (brush, font, ...)
MAX_SEARCH_RESULTS = 15  # per search (server docstring: same)
MAX_HELP_LENGTH = 1000  # characters of a procedure's help text; most are under 100
MAX_QUERY_LENGTH = 200

# GIMP's own argument types, by GType name, as the kinds describe_procedure reports.
OBJECT_KINDS = {
    "GimpImage": "image",
    "GimpDrawable": "drawable",
    "GimpLayer": "layer",
    "GimpTextLayer": "layer",
    "GimpVectorLayer": "layer",
    "GimpGroupLayer": "layer",
    "GimpLinkLayer": "layer",
    "GimpChannel": "channel",
    "GimpItem": "item",
    "GimpPath": "path",
    "GimpLayerMask": "layer mask",
    "GimpRasterizable": "layer",  # text and vector layers
    "GimpCoreObjectArray": "drawables",  # a list, e.g. the layers a plug-in works on
    "GFile": "file",
    "GimpExportOptions": "export options",  # file exports: leave out for the defaults
    "GimpBrush": "brush",
    "GimpFont": "font",
    "GimpPattern": "pattern",
    "GimpGradient": "gradient",
    "GimpPalette": "palette",
    "GimpResource": "resource",
    "GimpDoubleArray": "numbers",
    "GimpInt32Array": "integers",
    "GStrv": "texts",
    "GimpUnit": "unit",
}


def is_hidden(name: str) -> bool:
    """True for a procedure models never see or call (see HIDDEN_PROCEDURES)."""
    return (
        name in HIDDEN_PROCEDURES
        or name.startswith(HIDDEN_PREFIXES)
        or name.endswith(HIDDEN_SUFFIXES)
    )


def visible_procedures() -> list[str]:
    """The names of every procedure a model may see, sorted."""
    everything = Gimp.get_pdb().query_procedures(*[".*"] * 8)  # 8 fields, all matching
    return sorted(name for name in everything if not is_hidden(name))


def menu_text(procedure: Gimp.Procedure) -> str | None:
    """Where it sits in GIMP's menus, e.g. "Filters > Light and Shadow > Drop Shadow"."""
    paths = procedure.get_menu_paths()
    if not paths:
        return None
    # "<Image>/Filters/Light and Shadow/[Shadow]": drop the "<Image>" root and the
    # [sections] (groups inside a menu, not submenus), then add the item's own label
    # without "_" and "...".
    parts = [part for part in paths[0].split("/")[1:] if not part.startswith("[")]
    label = (procedure.get_menu_label() or "").replace("_", "").removesuffix("...")
    return " > ".join([*parts, label] if label else parts)


def searchable(text: str) -> str:
    """Lowercase, with dashes and underscores as spaces: "drop shadow" finds "drop-shadow"."""
    return text.lower().replace("-", " ").replace("_", " ")


def argument_kind(spec: GObject.ParamSpec) -> str:
    """What a procedure argument takes, in plain words ("other": no simple form)."""
    kind = setting_kind(spec)  # number, integer, boolean, color, choice (enums)
    if kind is not None:
        return kind
    type_name = spec.value_type.name
    if type_name == "gchararray":
        return "choice" if isinstance(spec, Gimp.ParamChoice) else "text"
    return OBJECT_KINDS.get(type_name, "other")


def describe_argument(spec: GObject.ParamSpec) -> JsonDict:
    """One argument (or return value) as JSON: name, description, kind, default, limits."""
    kind = argument_kind(spec)
    if kind != "color" and setting_kind(spec) is not None:
        return describe_setting(spec)  # numbers, on/off, enums: as describe_filter shows them
    info: JsonDict = {
        "name": spec.name,
        "description": spec.get_blurb() or spec.get_nick() or "",
        "kind": kind,
    }
    if kind == "choice":  # a text choice, e.g. PNG's "format"
        info["choices"] = list(Gimp.param_spec_choice_get_choice(spec).list_nicks())
        info["default"] = spec.default_value
    elif kind == "text" and spec.default_value is not None:
        info["default"] = spec.default_value
    elif kind == "color":  # GIMP's color arguments may have no default
        default = spec.get_default_value()
        if default is not None:
            info["default"] = color_to_hex(default)
    return info


def describe_procedure(name: str) -> JsonDict:
    """Everything a model needs to call a procedure: what it does and its arguments."""
    procedure = Gimp.get_pdb().lookup_procedure(name)
    blurb = procedure.get_blurb() or ""
    help_text = procedure.get_help() or ""
    if len(help_text) > MAX_HELP_LENGTH:
        help_text = help_text[:MAX_HELP_LENGTH].rstrip() + "..."
    return {
        "name": name,
        "description": blurb,
        "help": help_text,
        "type": procedure.get_proc_type().value_nick,  # internal, plugin or temporary
        "menu": menu_text(procedure),
        "image_types": procedure.get_image_types() or None,  # e.g. "RGB* GRAY*"
        "deprecated": "deprecated" in (blurb + help_text).lower(),
        # run-mode is left out: the bridge always runs procedures without dialogs.
        "arguments": [
            describe_argument(spec) for spec in procedure.get_arguments() if spec.name != "run-mode"
        ],
        "returns": [describe_argument(spec) for spec in procedure.get_return_values()],
    }


def handle_search_procedures(args: JsonDict) -> JsonDict:
    """Find procedures by words, or describe one fully by its exact name. Changes nothing."""
    query = args.get("query")
    if not isinstance(query, str) or not searchable(query).split() or len(query) > MAX_QUERY_LENGTH:
        raise CommandError(
            "InvalidArgument",
            f"'query' must be words, at most {MAX_QUERY_LENGTH} characters",
            'e.g. {"query": "drop shadow"}, or an exact name like "script-fu-drop-shadow"',
        )
    names = visible_procedures()
    if query.strip() in names:
        return {"procedure": describe_procedure(query.strip())}
    words = searchable(query).split()

    in_name, elsewhere = [], []
    for name in names:
        procedure = Gimp.get_pdb().lookup_procedure(name)
        description = procedure.get_blurb() or ""
        menu = menu_text(procedure)
        text = searchable(" ".join([name, description, menu or ""]))
        if all(word in text for word in words):
            found = {"name": name, "description": description, "menu": menu}
            name_has_all = all(word in searchable(name) for word in words)
            (in_name if name_has_all else elsewhere).append(found)
    matches = in_name + elsewhere  # names that say it all first
    result: JsonDict = {
        "query": query,
        "total": len(matches),
        "procedures": matches[:MAX_SEARCH_RESULTS],
    }
    if len(matches) > MAX_SEARCH_RESULTS:
        result["note"] = f"Showing {MAX_SEARCH_RESULTS} of {len(matches)}: add words to narrow it."
    elif not matches:
        result["note"] = (
            "Nothing found: try fewer or other words. GEGL filters (blur, noise, emboss...) "
            "aren't procedures: see apply_filter and describe_filter."
        )
    return result


# Kinds call_procedure takes by id, and where to look the id up.
ITEM_KINDS = ("layer", "drawable", "channel", "item", "path", "layer mask")
# Resources are given by name; the procedure lists every name (for the hint).
RESOURCE_KINDS = {
    "brush": (Gimp.Brush, "gimp-brushes-get-list"),
    "font": (Gimp.Font, "gimp-fonts-get-list"),
    "pattern": (Gimp.Pattern, "gimp-patterns-get-list"),
    "gradient": (Gimp.Gradient, "gimp-gradients-get-list"),
    "palette": (Gimp.Palette, "gimp-palettes-get-list"),
}
UNITS = {
    "pixels": Gimp.Unit.pixel,
    "inches": Gimp.Unit.inch,
    "millimeters": Gimp.Unit.mm,
    "points": Gimp.Unit.point,
    "picas": Gimp.Unit.pica,
    "percent": Gimp.Unit.percent,
}
# A procedure whose name has one of these words writes the files it is given; GIMP
# replaces an existing file without asking (verified), so call_procedure asks first.
WRITING_WORDS = ("export", "save")


def writes_files(name: str) -> bool:
    """True for procedures that save their file arguments (file-png-export, gimp-file-save)."""
    return any(word in name.split("-") for word in WRITING_WORDS)


def wrong_value(spec: GObject.ParamSpec, wanted: str, example: str) -> CommandError:
    """The error for a value of the wrong kind, naming the argument and an example."""
    return CommandError(
        "InvalidArgument",
        f"'{spec.name}' must be {wanted}",
        f'e.g. "{spec.name}": {example}. search_procedures with the exact name lists the arguments.',
    )


def find_item(spec: GObject.ParamSpec, value: object, wanted: GObject.GType) -> Gimp.Item:
    """The layer, channel or path with this id, if it is a `wanted` (else InvalidArgument).

    `wanted` is the argument's type, or for a list argument the type of its items.
    """
    what = OBJECT_KINDS.get(wanted.name, "item")
    if not isinstance(value, int) or isinstance(value, bool):
        raise wrong_value(spec, f"a {what} id", "4")
    item = Gimp.Item.get_by_id(value)
    if item is None or not item.is_valid() or not GObject.type_is_a(item.__gtype__, wanted):
        raise CommandError(
            "InvalidArgument",
            f"'{spec.name}': no {what} with id {value}",
            "get_image_state lists the ids of layers (and groups) in an image.",
        )
    return item


def find_image_by_id(spec: GObject.ParamSpec, value: object) -> Gimp.Image:
    """The open image with this id (else InvalidArgument)."""
    if not isinstance(value, int) or isinstance(value, bool):
        raise wrong_value(spec, "an image id", "1")
    return find_image({"image_id": value})


def checked_number(spec: GObject.ParamSpec, value: object, kind: str) -> float:
    """A number within the argument's range: GIMP silently ignores one outside it."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise wrong_value(spec, f"a {kind}", "1")
    if kind == "integer" and not isinstance(value, int):
        raise wrong_value(spec, "a whole number", "1")
    if not spec.minimum <= value <= spec.maximum:
        raise CommandError(
            "InvalidArgument",
            f"'{spec.name}' must be from {spec.minimum:g} to {spec.maximum:g}, not {value}",
            "GIMP would ignore a value outside the range and keep the old one.",
        )
    return value


def checked_choice(spec: GObject.ParamSpec, value: object) -> str:
    """One of the argument's choice names (enums or text choices); GIMP takes the name."""
    if spec.value_type.is_a(GObject.TYPE_ENUM):
        choices = choice_names(spec)
    else:
        choices = list(Gimp.param_spec_choice_get_choice(spec).list_nicks())
    if value not in choices:
        raise CommandError(
            "InvalidArgument",
            f"'{spec.name}' must be one of: {', '.join(choices)}",
            f'Give the name, e.g. "{spec.name}": "{choices[0]}".',
        )
    return str(value)


def gimp_array(array_type: type, setter: Callable[..., None], values: list) -> object:
    """A GIMP number list (Gimp.DoubleArray, Gimp.Int32Array) for a procedure argument."""
    holder = GObject.Value(array_type)
    setter(holder, values)
    return holder.get_boxed()  # the array itself: a GObject.Value is refused (verified)


def number_list(spec: GObject.ParamSpec, value: object, kind: str) -> object:
    """A list of numbers (or whole numbers) as GIMP's array type."""
    whole = kind == "integers"
    if (
        not isinstance(value, list)
        or not all(isinstance(v, int) if whole else isinstance(v, int | float) for v in value)
        or any(isinstance(v, bool) for v in value)
    ):
        raise wrong_value(spec, f"a list of {'whole ' if whole else ''}numbers", "[10, 10, 50, 50]")
    if whole:
        return gimp_array(Gimp.Int32Array, Gimp.value_set_int32_array, value)
    return gimp_array(Gimp.DoubleArray, Gimp.value_set_double_array, [float(v) for v in value])


def object_list(spec: GObject.ParamSpec, value: object) -> list[GObject.Object]:
    """A list of layer (or image) ids as the objects a list argument takes."""
    if not isinstance(value, list) or not value:
        raise wrong_value(spec, "a list of layer ids", "[4]")
    object_type = Gimp.param_spec_core_object_array_get_object_type(spec)
    if object_type.is_a(Gimp.Image.__gtype__):
        return [find_image_by_id(spec, v) for v in value]
    if not object_type.is_a(Gimp.Item.__gtype__):
        raise CommandError(
            "InvalidArgument",
            f"'{spec.name}' takes a list call_procedure can't build",
            "Use execute_python for this procedure.",
        )
    return [find_item(spec, v, object_type) for v in value]


def procedure_value(
    spec: GObject.ParamSpec, value: object, *, writes: bool, overwrite: bool
) -> object:
    """A model's JSON value for one argument, checked and turned into what GIMP takes."""
    kind = argument_kind(spec)
    if kind in ("number", "integer"):
        return checked_number(spec, value, kind)
    if kind == "boolean":
        if not isinstance(value, bool):
            raise wrong_value(spec, "true or false", "true")
        return value
    if kind == "choice":
        return checked_choice(spec, value)
    if kind == "text":
        if not isinstance(value, str):
            raise wrong_value(spec, "text", '"hello"')
        return value
    if kind == "texts":
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise wrong_value(spec, "a list of texts", '["a", "b"]')
        return value
    if kind == "color":
        if not is_allowed_color(value):
            raise wrong_value(spec, "a hex color", '"#ff6600"')
        return ORIGINAL_COLOR_NEW(value)
    if kind == "image":
        return find_image_by_id(spec, value)
    if kind in ITEM_KINDS:
        return find_item(spec, value, spec.value_type)
    if kind == "drawables":
        return object_list(spec, value)
    if kind in ("numbers", "integers"):
        return number_list(spec, value, kind)
    if kind == "file":
        path = require_path(value, spec.name)
        if writes and path.exists() and not overwrite:
            raise CommandError(
                "FileExists",
                f"{path} already exists",
                "Pick another name, or pass overwrite=true if replacing it is really wanted.",
            )
        return Gio.File.new_for_path(str(path))
    if kind in RESOURCE_KINDS:
        resource_class, list_procedure = RESOURCE_KINDS[kind]
        resource = resource_class.get_by_name(value) if isinstance(value, str) else None
        if resource is None:
            raise CommandError(
                "InvalidArgument",
                f"'{spec.name}': no {kind} named {value!r}",
                f"call_procedure {list_procedure} lists the names.",
            )
        return resource
    if kind == "unit":
        if not isinstance(value, str) or value not in UNITS:
            raise wrong_value(spec, f"one of {', '.join(UNITS)}", '"pixels"')
        return UNITS[value]()
    raise CommandError(  # export options, displays, parasites, raw bytes, ...
        "InvalidArgument",
        f"call_procedure can't set '{spec.name}' ({kind})",
        "Leave it out for its default, or use execute_python for this procedure.",
    )


def reply_value(value: Any) -> object:  # noqa: ANN401  (GIMP classes are untyped stubs)
    """A procedure's return value as JSON: ids for images and layers, names for the rest."""
    if isinstance(value, Gimp.Image | Gimp.Item):
        return value.get_id()
    if isinstance(value, Gimp.Resource | Gimp.Unit):
        return value.get_name()
    if isinstance(value, Gio.File):
        return value.get_path()
    if isinstance(value, Gegl.Color):
        return color_to_hex(value)
    if isinstance(value, Gimp.DoubleArray):  # read through a GValue (get_values fails)
        return list(Gimp.value_get_double_array(GObject.Value(Gimp.DoubleArray, value)))
    if isinstance(value, Gimp.Int32Array):
        return list(Gimp.value_get_int32_array(GObject.Value(Gimp.Int32Array, value)))
    if isinstance(value, GObject.GEnum):
        return value.value_nick
    if isinstance(value, list | tuple):
        return [reply_value(v) for v in value]
    return to_json_value(value)


def touched_image(values: Iterable[Any]) -> Gimp.Image | None:
    """The first image among these values, or the image of the first layer (or path)."""
    for value in values:
        for one in value if isinstance(value, list) else [value]:
            if isinstance(one, Gimp.Image):
                return one
            if isinstance(one, Gimp.Item):
                return one.get_image()
    return None


def handle_call_procedure(args: JsonDict) -> JsonDict:
    """Run one PDB procedure with checked arguments, as one undo step of its image."""
    name = args.get("name")
    if (
        not isinstance(name, str)
        or is_hidden(name)
        or Gimp.get_pdb().lookup_procedure(name) is None
    ):
        raise CommandError(
            "UnknownProcedure",
            f"no procedure named {name!r} can be called",
            'Find one with search_procedures (words, e.g. "drop shadow").',
        )
    given = args.get("args", {})
    if not isinstance(given, dict):
        raise CommandError("InvalidArgument", "'args' must be an object", 'e.g. {"image": 1}')
    procedure = Gimp.get_pdb().lookup_procedure(name)
    specs = {spec.name: spec for spec in procedure.get_arguments()}
    unknown = [key for key in given if key not in specs or key == "run-mode"]
    if unknown:
        names = ", ".join(key for key in specs if key != "run-mode") or "none"
        raise CommandError(
            "InvalidArgument",
            f"{name} has no argument {', '.join(map(repr, unknown))}",
            f"Its arguments: {names}. run-mode is always non-interactive.",
        )
    writes, overwrite = writes_files(name), read_flag(args, "overwrite")
    values = {
        key: procedure_value(specs[key], value, writes=writes, overwrite=overwrite)
        for key, value in given.items()
    }
    config = procedure.create_config()
    if "run-mode" in specs:
        config.set_property("run-mode", Gimp.RunMode.NONINTERACTIVE)  # never a dialog
    for key, value in values.items():
        if isinstance(value, list) and argument_kind(specs[key]) == "drawables":
            config.set_core_object_array(key, value)
        else:
            config.set_property(key, value)

    image = touched_image(values.values())
    with one_undo_step(image) if image is not None else contextlib.nullcontext():
        result = procedure.run(config)
    status = result.index(0)
    if status != Gimp.PDBStatusType.SUCCESS:
        message = result.index(1) if result.length() > 1 else None
        raise CommandError(
            "ProcedureFailed",
            f"{name} failed ({status.value_nick})"
            + (f": {message}" if isinstance(message, str) else ""),
            "search_procedures with the exact name shows its arguments and their ranges.",
        )
    returned = {
        spec.name: result.get_core_object_array(index)  # index() can't read these (verified)
        if argument_kind(spec) == "drawables"
        else result.index(index)
        for index, spec in enumerate(procedure.get_return_values(), start=1)
    }
    if image is None:  # a procedure that made an image (e.g. a file loader): show that
        image = touched_image(returned.values())
    reply: JsonDict = {"name": name, "returned": {k: reply_value(v) for k, v in returned.items()}}
    if image is not None and image.is_valid():
        reply["image_id"] = image.get_id()
    return reply
