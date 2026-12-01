"""Translate CAD-Agent-Hub datum, body and surface workflows to Creo operations."""

import re
from functools import partial
from pathlib import Path

from .catalog import BOOLEAN, NUMBER, POSITIVE, STRING, choices, schema
from .native_schema import ENTITY_ID, ID_SET, LABEL, POINT3, variant
from .workflow import array

QUILT = {"oneOf": [schema({"quilt_id": ENTITY_ID}), schema({"surface_step": LABEL})]}
QUILT_OR_BODY = {"oneOf": [*QUILT["oneOf"], schema({"body_id": ENTITY_ID})]}
DIRECTION = choices("forward", "reverse")
REFERENCE_KINDS = choices("datum_plane", "axis", "face", "edge", "curve", "point", "coordinate_system", "surface_set")
REFERENCE = schema({"type": REFERENCE_KINDS, "id": ENTITY_ID})
LIBRARY_FIELDS = {"library": {**STRING, "maxLength": 250}, "library_variant": LABEL}
LIBRARY_BINDING = schema({"prompt": STRING, "item": REFERENCE})
VARIABLE = schema({"name": STRING, "value": NUMBER})
TRIMMER = {"oneOf": [*QUILT["oneOf"], schema({"plane_name": STRING}), schema({"curve_id": ENTITY_ID})]}
PROJECTION_DIRECTION = {"oneOf": [
    schema({"plane_name": STRING}), schema({"axis_name": STRING}), schema({"straight_curve_id": ENTITY_ID}),
]}

STEPS = [
    variant("datum_points", {"id": LABEL,
                            "points": array(schema({"label": LABEL, "xyz_mm": POINT3}), maximum=100)}),
    variant("datum_frame", {"id": LABEL, "origin_mm": POINT3, "rotation_deg": POINT3},
            ("rotation_deg",)),
    variant("reinforcing_rib", {"id": LABEL, "profile": LABEL, "width_mm": POSITIVE,
                                "side": choices("centered", "forward", "reverse")}, ("side",)),
    variant("mirror_geometry", {"id": LABEL, "plane_id": ENTITY_ID, "surface_set_ids": ID_SET},
            ("surface_set_ids",)),
    variant("fill_profile", {"id": LABEL, "profile": LABEL}),
    variant("offset_surface", {"id": LABEL, "surface": QUILT, "offset_mm": POSITIVE, "direction": DIRECTION},
            ("direction",)),
    variant("thicken_surface", {"id": LABEL, "surface": QUILT, "wall_mm": POSITIVE, "separate_body": BOOLEAN,
                                "side": choices("centered", "forward", "reverse")},
            ("side", "separate_body")),
    variant("enclose_solid", {"id": LABEL, "surface": QUILT, "separate_body": BOOLEAN},
            ("separate_body",)),
    variant("trim_surface", {"id": LABEL, "surface": QUILT, "cutter": TRIMMER,
                            "keep_region": choices("first", "second")}),
    variant("join_surfaces", {"id": LABEL, "first": QUILT, "second": QUILT}),
    variant("project_curve_to_surface", {"id": LABEL, "surface": QUILT, "curve_id": ENTITY_ID,
                                        "along": PROJECTION_DIRECTION, "direction": DIRECTION}, ("direction",)),
    variant("combine_bodies", {"id": LABEL, "target_body": ENTITY_ID, "other_bodies": ID_SET,
                               "operation": choices("merge", "cut", "common_volume"), "retain_cutter": BOOLEAN},
            ("retain_cutter",)),
    variant("duplicate_geometry", {"id": LABEL, "items": array(QUILT_OR_BODY, unique=True),
                                   "move_mm": POINT3, "rotate_deg": POINT3}, ("move_mm", "rotate_deg")),
    variant("remove_features", {"id": LABEL, "feature_ids": ID_SET, "include_dependents": BOOLEAN},
            ("include_dependents",)),
    variant("place_library_feature", {"id": LABEL, **LIBRARY_FIELDS,
                                      "bindings": array(LIBRARY_BINDING, minimum=0),
                                      "variables": array(VARIABLE, minimum=0)},
            ("library_variant", "variables")),
]


def _ref(kind, item):
    return {"kind": kind, "label" if isinstance(item, str) else "id": item}


def _choice(values, options):
    key, value = next(iter(values.items()))
    return _ref(options[key], value)


QUILT_KINDS = {"quilt_id": "quilt", "surface_step": "quilt_feature"}
_quilt = partial(_choice, options=QUILT_KINDS)


def _strip_name(name):
    if any(char in name for char in ('*', '?', '/', '\\')) or name.strip() != name:
        raise ValueError("Supply an exact Creo reference name.")
    return name


def library_path(value):
    path = Path(value)
    if not path.is_absolute() or not path.is_file() or not re.search(r"\.gph(?:\.\d+)?$", path.name, re.IGNORECASE):
        raise ValueError("Supply an existing absolute Creo UDF .gph file path.")
    if len(str(path.resolve())) > 250:
        raise ValueError("The resolved Creo library path is too long.")
    return str(path.resolve())


def _keyed(rows, key, value, *, convert=lambda value: value):
    result = {}
    names = set()
    for row in rows:
        name = row[key]
        folded = name.casefold()
        if folded in names or not name.strip() or name.strip() != name:
            raise ValueError("Each exact Creo prompt or variable name must appear once.")
        names.add(folded)
        result[name] = convert(row[value])
    return result


def _library_reference(item):
    kind = {"face": "surface", "coordinate_system": "csys", "surface_set": "quilt"}.get(
        item["type"], item["type"])
    return _ref(kind, item["id"])


def operation(step):
    label = step["id"]
    reverse = "negative" if step.get("direction") == "reverse" else "positive"
    side = {"forward": "positive", "reverse": "negative", "centered": "symmetric"}[step.get("side", "centered")]
    match step["kind"]:
        case "datum_points":
            points = step["points"]
            if len({point["label"] for point in points}) != len(points):
                raise ValueError("Each datum point has to have a unique label.")
            return {"op": "datum_points", "label": label,
                    "points": [{"name": point["label"], "position": point["xyz_mm"]} for point in points]}
        case "datum_frame":
            return {"op": "datum_csys", "label": label, "translation": step["origin_mm"],
                    "rotation": step.get("rotation_deg", [0, 0, 0])}
        case "reinforcing_rib":
            return {"op": "rib", "label": label, "sketch": step["profile"], "thickness": step["width_mm"], "side": side}
        case "mirror_geometry":
            refs = [_ref("quilt", item) for item in step.get("surface_set_ids", [])] or [{"kind": "part"}]
            return {"op": "mirror", "label": label, "plane": _ref("datum_plane", step["plane_id"]),
                    "references": refs}
        case "fill_profile":
            return {"op": "surface_fill", "label": label, "sketch": step["profile"]}
        case "offset_surface":
            return {"op": "surface_offset", "label": label, "reference": _quilt(step["surface"]),
                    "distance": step["offset_mm"], "side": reverse}
        case "thicken_surface":
            return {"op": "thicken", "label": label, "reference": _quilt(step["surface"]),
                    "thickness": step["wall_mm"], "side": side, "new_body": step.get("separate_body", False)}
        case "enclose_solid":
            return {"op": "solidify", "label": label, "reference": _quilt(step["surface"]),
                    "new_body": step.get("separate_body", False)}
        case "trim_surface":
            cutter = _choice(step["cutter"], {**QUILT_KINDS, "plane_name": "datum_plane", "curve_id": "curve"})
            if "label" in cutter:
                _strip_name(cutter["label"])
            target = _quilt(step["surface"])
            if target == cutter:
                raise ValueError("The trimming surface and cutter must differ.")
            return {"op": "surface_trim", "label": label, "target": target, "tool": cutter,
                    "keep_side": "one" if step["keep_region"] == "first" else "two"}
        case "join_surfaces":
            first, second = _quilt(step["first"]), _quilt(step["second"])
            if first == second:
                raise ValueError("Select two distinct surface sets to join.")
            return {"op": "quilt_merge", "label": label, "target": first, "tool": second}
        case "project_curve_to_surface":
            direction = _choice(step["along"], {"plane_name": "datum_feature", "axis_name": "datum_axis_feature",
                                                 "straight_curve_id": "curve"})
            if "label" in direction:
                _strip_name(direction["label"])
            return {"op": "project_curve", "label": label, "target": _quilt(step["surface"]),
                    "source": _ref("curve", step["curve_id"]), "direction_ref": direction, "side": reverse}
        case "combine_bodies":
            target, cutters = step["target_body"], step["other_bodies"]
            method = {"merge": "union", "cut": "subtract", "common_volume": "intersect"}[step["operation"]]
            retain = step.get("retain_cutter", False)
            if target in cutters:
                raise ValueError("The target body cannot also be a cutter.")
            if method == "subtract" and len(cutters) != 1:
                raise ValueError("Select one cutter body for a cut.")
            if retain and method != "subtract":
                raise ValueError("A cutter can be retained when cutting only.")
            return {"op": "boolean_bodies", "label": label, "method": method, "targets": [_ref("body", target)],
                    "tools": [_ref("body", item) for item in cutters], "keep_tools": retain}
        case "duplicate_geometry":
            items = [_choice(item, {**QUILT_KINDS, "body_id": "body"}) for item in step["items"]]
            types = {item["kind"] for item in items}
            if "body" in types and len(types) > 1:
                raise ValueError("Duplicate bodies and surface sets in separate steps.")
            move, rotation = step.get("move_mm", [0, 0, 0]), step.get("rotate_deg", [0, 0, 0])
            if all(abs(value) < 1e-9 for value in [*move, *rotation]):
                raise ValueError("Geometry duplication needs a nonzero translation or rotation.")
            return {"op": "geometry_transform", "label": label, "references": items,
                    "translation": move, "rotation": rotation, "keep_original": True}
        case "remove_features":
            return {"op": "feature_state", "action": "delete", "targets": step["feature_ids"],
                    "include_dependencies": step.get("include_dependents", False)}
        case "place_library_feature":
            result = {"op": "udf_create", "label": label, "file_path": library_path(step["library"]),
                      "references": _keyed(step["bindings"], "prompt", "item", convert=_library_reference),
                      "dimensions": _keyed(step.get("variables", []), "name", "value")}
            if "library_variant" in step:
                result["instance"] = step["library_variant"]
            return result
    raise ValueError(f"Unknown geometry step {step['kind']}.")
