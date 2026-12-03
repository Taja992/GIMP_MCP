"""Guard: the limits the model sees are the limits the bridge enforces.

The server checks a tool's arguments before GIMP (pydantic `Field` limits and
`Literal` choices), and the bridge checks them again. If the two drift, the server
lets through values GIMP refuses, or refuses values GIMP would take. This compares
the tools' real JSON schemas (what `list_tools` sends the model) with the bridge's
constants.

Older pairs are guarded next to their tools: filters (test_adjust), generators
(test_texture), layer modes (test_layers), checkpoints, palettes, variants, export
types and procedure search. Gradient shapes aren't here: the bridge builds that
list from GIMP's own enum at runtime, so only GIMP can list it.
"""

import copy
from typing import Any

import pytest
from helpers import bridge_constant, bridge_dict_keys
from mcp import Client

pytestmark = pytest.mark.anyio

Schemas = dict[str, dict[str, Any]]  # tool name -> its input schema
Limits = tuple[float, float]  # (lowest, highest): a number, or a list's length


def bridge_tuple(name: str) -> tuple[Any, ...]:
    value = bridge_constant(name)
    assert isinstance(value, tuple), f"{name} is not a tuple"
    return value


def up_to(name: str, lowest: float = 1) -> Limits:
    """From `lowest` to the bridge's `name` constant."""
    highest = bridge_constant(name)
    assert isinstance(highest, int | float), f"{name} is not a number"
    return (lowest, highest)


canvas, stroke = up_to("MAX_CANVAS_SIZE"), up_to("MAX_STROKE_WIDTH")
gradient_colors = up_to("MAX_GRADIENT_COLORS", lowest=2)
adjust_ranges = bridge_constant("ADJUST_RANGES")
assert isinstance(adjust_ranges, dict)
# (tool, argument) -> what the bridge accepts.
RANGES: dict[tuple[str, str], Limits] = {
    ("create_canvas", "width"): canvas,
    ("create_canvas", "height"): canvas,
    ("resize_canvas", "width"): canvas,
    ("resize_canvas", "height"): canvas,
    ("transform_layer", "width"): canvas,
    ("transform_layer", "height"): canvas,
    ("draw_shape", "stroke_width"): stroke,
    ("update_layer", "stroke_width"): stroke,
    ("draw_gradient", "colors"): gradient_colors,
    ("generate_texture", "colors"): gradient_colors,
    ("add_text", "size"): up_to("MAX_TEXT_SIZE"),
    ("select_by_color", "threshold"): up_to("MAX_THRESHOLD", lowest=0),
    ("adjust_colors", "posterize"): bridge_tuple("POSTERIZE_LEVELS"),
    ("generate_map_set", "strength"): bridge_tuple("STRENGTH_RANGE"),
    **{("adjust_colors", name): limits for name, limits in adjust_ranges.items()},
}
CHOICES: dict[tuple[str, str], tuple[str, ...]] = {
    ("draw_shape", "shape"): bridge_tuple("BOX_SHAPES") + bridge_tuple("POINT_SHAPES"),
    ("select_region", "shape"): bridge_tuple("REGION_SHAPES"),
    ("select_region", "operation"): bridge_dict_keys("CHANNEL_OPS"),
    ("select_by_color", "operation"): bridge_dict_keys("CHANNEL_OPS"),
    ("transform_layer", "operation"): bridge_tuple("TRANSFORMS"),
    ("transform_layer", "direction"): bridge_tuple("FLIP_DIRECTIONS"),
    ("add_text", "align"): bridge_dict_keys("JUSTIFY"),
}
MAX_NAME_LENGTH = bridge_constant("MAX_NAME_LENGTH")
NAME_ARGUMENTS = ("name", "compare")  # layer/palette/file names; compare names a checkpoint
# call_procedure's name is a GIMP procedure (test_procedures checks its limit), not ours.
NOT_OUR_NAMES = {("call_procedure", "name")}


def argument(schemas: Schemas, tool: str, name: str) -> dict[str, Any]:
    """One argument's schema; for an optional one, the part that isn't null."""
    schema = schemas[tool]["properties"][name]
    for option in schema.get("anyOf", []):
        if option.get("type") != "null":
            return option
    return schema


def mismatches(schemas: Schemas) -> list[str]:
    """Every place where a tool's schema and the bridge disagree, in words."""
    found = []
    for (tool, name), (low, high) in RANGES.items():
        schema = argument(schemas, tool, name)
        keys = ("minItems", "maxItems") if "maxItems" in schema else ("minimum", "maximum")
        seen = (schema.get(keys[0]), schema.get(keys[1]))
        if seen != (low, high):
            found.append(f"{tool}.{name}: server {seen}, bridge {(low, high)}")
    for (tool, name), choices in CHOICES.items():
        seen = tuple(argument(schemas, tool, name).get("enum", ()))
        if seen != choices:
            found.append(f"{tool}.{name}: server {seen}, bridge {choices}")
    for tool, schema in schemas.items():
        for name in NAME_ARGUMENTS:
            if name in schema["properties"] and (tool, name) not in NOT_OUR_NAMES:
                length = argument(schemas, tool, name).get("maxLength")
                if length != MAX_NAME_LENGTH:
                    found.append(f"{tool}.{name}: server {length}, bridge {MAX_NAME_LENGTH}")
    return found


@pytest.fixture
async def schemas(mcp_client: Client) -> Schemas:
    return {tool.name: tool.input_schema for tool in (await mcp_client.list_tools()).tools}


async def test_server_limits_match_the_bridge(schemas: Schemas):
    assert mismatches(schemas) == []


async def test_bridge_limit_guard_fires(schemas: Schemas):
    broken = copy.deepcopy(schemas)
    broken["add_text"]["properties"]["size"]["maximum"] = 1999
    broken["select_region"]["properties"]["shape"]["enum"].append("star")
    broken["fill"]["properties"]["name"]["anyOf"][0]["maxLength"] = 50

    assert mismatches(broken) == [
        "add_text.size: server (1, 1999), bridge (1, 2000)",
        "select_region.shape: server ('rectangle', 'ellipse', 'all', 'none', 'invert', 'star'),"
        " bridge ('rectangle', 'ellipse', 'all', 'none', 'invert')",
        "fill.name: server 50, bridge 100",
    ]
