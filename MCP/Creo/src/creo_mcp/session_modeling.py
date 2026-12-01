"""Model edits that require a live, in-process Creo modeling connection."""

from __future__ import annotations

from dataclasses import dataclass

from .catalog import INDEX, POSITIVE, choices, schema
from .native import NativeError, _check_finite, _tool
from .workflow import array


CAD_NAME = {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,31}$"}
SYMBOL = {"type": "string", "pattern": "^d[0-9]+$"}
SIZE = schema({"length_mm": POSITIVE, "width_mm": POSITIVE})
FOUR_EDGES = {**array(INDEX, minimum=4, maximum=4, unique=True)}
RECYCLE_VERSIONS = {"recycle_previous_versions": {"const": True}}
MODEL_PAIR = {"assembly": CAD_NAME, "sheet_part": CAD_NAME, **RECYCLE_VERSIONS}
PROFILE_DIMENSIONS = schema({"length": SYMBOL, "width": SYMBOL})


@dataclass(frozen=True)
class Definition:
    name: str
    description: str
    required_operations: tuple[str, ...]
    fields: dict


DEFINITIONS = (
    Definition("sheet_drive_from_layout", "Link two planar sheet-wall sketch dimensions to a standard assembly skeleton. "
               "Checks associativity before saving and recycles earlier saved versions of the affected models.",
               ("creo_link_project_sheetmetal_wall_to_skeleton",),
               {**MODEL_PAIR, "skeleton": CAD_NAME, "occurrence_id": INDEX, "skeleton_feature": CAD_NAME,
                "sheet_profile": CAD_NAME, "sheet_profile_id": INDEX, "skeleton_dimensions": PROFILE_DIMENSIONS,
                "sheet_dimensions": PROFILE_DIMENSIONS, "expected_size": SIZE, "thickness_mm": POSITIVE}),
    Definition("sheet_flip_base_wall", "Move a checked planar sheet wall to the positive side of its sketch plane, "
               "then recycle earlier saved versions of the affected models.",
               ("creo_reverse_project_sheetmetal_planar_wall_to_positive_z",),
               {**MODEL_PAIR, "feature": CAD_NAME, "feature_id": INDEX, "thickness_dimension": SYMBOL,
                "wall_dimensions": PROFILE_DIMENSIONS, "expected_size": SIZE, "thickness_mm": POSITIVE}),
    Definition("skeleton_extend_face_outline", "Create a centered solid feature offset from a checked skeleton face outline "
               "and recycle earlier saved versions of the affected models.",
               ("creo_create_project_skeleton_surface_inset_extrusion",
                "creo_create_project_skeleton_surface_outset_extrusion"),
               {"assembly": CAD_NAME, "skeleton": CAD_NAME, "new_feature": CAD_NAME, "face_id": INDEX,
                "shape": choices("inset", "outset"), "offset_mm": POSITIVE, "height_mm": POSITIVE,
                "expected_outline": SIZE, **RECYCLE_VERSIONS}),
    Definition("sketch_center_live_rectangle", "Add horizontal and vertical symmetry to the active editable sketch rectangle.",
               ("creo_constrain_active_rectangle_symmetric_to_axes",), {"model": CAD_NAME, "expected_size": SIZE}),
    Definition("sketch_dimension_live_clearances", "Project four referenced edges and drive their clearances to the active rectangle.",
               ("creo_dimension_active_rectangle_four_side_insets",),
               {"model": CAD_NAME, "expected_size": SIZE, "clearance_mm": POSITIVE, "edge_ids": FOUR_EDGES,
                "sketch_feature": schema({"name": CAD_NAME, "id": INDEX})}),
)

TOOL_ROUTES = {f"creo_{entry.name}": entry for entry in DEFINITIONS}
TOOLS = {name: _tool(entry.name, entry.description, entry.fields,
                     required=tuple(key for key in entry.fields if key != "sketch_feature"), writes=True)
         for name, entry in TOOL_ROUTES.items()}


def _dimensions(target, dimensions, prefix):
    return {f"{prefix}length_symbol": target[dimensions]["length"],
            f"{prefix}width_symbol": target[dimensions]["width"]}


def _expected_size(args):
    return {"expected_length": args["expected_size"]["length_mm"],
            "expected_width": args["expected_size"]["width_mm"]}


def _request(tool, arguments):
    route = TOOL_ROUTES[tool]
    operation = route.required_operations[0]
    args = arguments
    match tool:
        case "creo_sheet_drive_from_layout":
            payload = {"expected_assembly": args["assembly"], "expected_skeleton": args["skeleton"],
                       "expected_sheetmetal": args["sheet_part"], "sheetmetal_component_feature_id": args["occurrence_id"],
                       "skeleton_feature_name": args["skeleton_feature"],
                       "sheetmetal_profile_feature_name": args["sheet_profile"],
                       "sheetmetal_profile_feature_id": args["sheet_profile_id"], "thickness": args["thickness_mm"],
                       **_expected_size(args), **_dimensions(args, "skeleton_dimensions", "skeleton_"),
                       **_dimensions(args, "sheet_dimensions", "sheetmetal_")}
        case "creo_sheet_flip_base_wall":
            payload = {"expected_assembly": args["assembly"], "expected_sheetmetal": args["sheet_part"],
                       "feature_name": args["feature"], "feature_id": args["feature_id"],
                       "thickness_symbol": args["thickness_dimension"], "thickness": args["thickness_mm"],
                       **_expected_size(args), **_dimensions(args, "wall_dimensions", "")}
        case "creo_skeleton_extend_face_outline":
            mode = args["shape"]
            payload = {"expected_assembly": args["assembly"], "expected_skeleton": args["skeleton"],
                       "feature_name": args["new_feature"], "surface_id": args["face_id"],
                       mode: args["offset_mm"], "depth": args["height_mm"]}
            expected = args["expected_outline"]
            if mode == "outset":
                operation = route.required_operations[1]
                payload.update(expected_surface_length=expected["length_mm"], expected_surface_width=expected["width_mm"])
            elif 2 * args["offset_mm"] >= min(expected.values()):
                raise NativeError("The inset must leave a positive outline in both axes.")
        case "creo_sketch_center_live_rectangle":
            payload = {"expected_model": args["model"], **_expected_size(args)}
        case "creo_sketch_dimension_live_clearances":
            dimensions = args["expected_size"]
            payload = {"expected_model": args["model"], "inner_length": dimensions["length_mm"],
                       "inner_width": dimensions["width_mm"], "inset": args["clearance_mm"],
                       "model_edge_ids": args["edge_ids"]}
            if "sketch_feature" in args:
                sketch = args["sketch_feature"]
                payload.update(feature_name=sketch["name"], feature_id=sketch["id"])
        case _:
            raise NativeError("Unknown current-session modeling command.")
    return operation, payload


async def execute(tool, arguments, adapter):
    _check_finite(arguments)
    operation, payload = _request(tool, arguments)
    result = await adapter.call(operation, payload, writes=True)
    if result.get("ok") is not True and result.get("success") is not True:
        raise NativeError("The current-session modeling connection did not confirm success.", write_outcome="unknown")
    return {"completed": True, "evidence": result}
