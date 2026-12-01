"""Project-owned native modeling contract and private Creo job adapter."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from dataclasses import dataclass
from math import hypot, isfinite, radians, tan
from pathlib import Path
from sys import float_info

from mcp import ClientSession, types

from . import native_geometry
from .catalog import BOOLEAN, DESTINATION, INDEX, NUMBER, POSITIVE, choices, schema
from .native_schema import ENTITY_ID, ID_SET, KEY, LABEL, POINT, POINT3, REVISION, variant
from .workflow import array


def _shape(kind, fields, optional=()):
    return variant(kind, {**fields, "label": LABEL, "construction": BOOLEAN},
                   (*optional, "label", "construction"))


SHAPE = {"oneOf": [
    _shape("rectangle", {"corner_a_mm": POINT, "corner_b_mm": POINT}),
    _shape("circle", {"center_mm": POINT, "diameter_mm": POSITIVE}),
    _shape("segment", {"from_mm": POINT, "to_mm": POINT}),
    _shape("centerline", {"from_mm": POINT, "to_mm": POINT}),
    _shape("arc", {"center_mm": POINT, "radius_mm": POSITIVE, "start_deg": NUMBER,
                   "sweep_deg": {"type": "number", "exclusiveMinimum": -360, "exclusiveMaximum": 360}}),
    _shape("ellipse", {"center_mm": POINT, "radius_x_mm": POSITIVE, "radius_y_mm": POSITIVE}),
    _shape("spline", {"points_mm": array(POINT, minimum=2, maximum=200), "closed": BOOLEAN}, ("closed",)),
    _shape("polyline", {"points_mm": array(POINT, minimum=2, maximum=200), "closed": BOOLEAN}, ("closed",)),
    _shape("nurbs", {"control_points_mm": array(POINT, minimum=2, maximum=200),
                     "degree": {"type": "integer", "minimum": 1, "maximum": 10},
                     "knots": array(NUMBER, maximum=211), "weights": array(POSITIVE, maximum=200)},
           ("knots", "weights")),
]}
SKETCH_REFERENCE = schema({"entity": LABEL, "point": choices("whole", "start", "end", "center")}, ("entity",))
SKETCH_CONSTRAINT = schema({
    "kind": choices("coincident", "horizontal", "vertical", "point_on", "tangent", "perpendicular",
                    "equal_radius", "parallel", "equal_length", "collinear"),
    "references": array(SKETCH_REFERENCE, maximum=2),
})
SKETCH_DIMENSION = schema({
    "label": LABEL, "kind": choices("length", "radius", "diameter", "distance", "horizontal", "vertical",
                                    "line_distance", "angle", "arc_angle", "ellipse_x_radius", "ellipse_y_radius"),
    "references": array(SKETCH_REFERENCE, maximum=3), "value": NUMBER, "position_mm": POINT,
}, ("label", "kind", "references", "value"))
PROFILE_FIELDS = {"profile": LABEL}
STEPS = {"type": "array", "minItems": 1, "maxItems": 100, "items": {"oneOf": [
    variant("profile", {
        "id": LABEL, "plane": choices("XY", "XZ", "YZ"), "offset_mm": NUMBER,
        "shapes": array(SHAPE), "dimensions": array(SKETCH_DIMENSION), "constraints": array(SKETCH_CONSTRAINT),
    }, ("offset_mm", "dimensions", "constraints")),
    variant("pad", {"id": LABEL, **PROFILE_FIELDS, "length_mm": POSITIVE, "separate_body": BOOLEAN}, ("separate_body",)),
    variant("pocket", {"id": LABEL, **PROFILE_FIELDS, "depth_mm": POSITIVE}),
    variant("bore", {"id": LABEL, "plane": choices("XY", "XZ", "YZ"), "offset_mm": NUMBER,
                     "center_mm": POINT, "diameter_mm": POSITIVE, "depth_mm": POSITIVE}, ("offset_mm",)),
    variant("turn", {"id": LABEL, **PROFILE_FIELDS, "axis_from_mm": POINT, "axis_to_mm": POINT,
                     "angle_deg": {**POSITIVE, "maximum": 360}, "remove_material": BOOLEAN},
            ("remove_material",)),
    variant("blend", {"id": LABEL, "profiles": {"type": "array", "minItems": 2, "maxItems": 20,
                                                "uniqueItems": True, "items": LABEL},
                      "transition": choices("ruled", "smooth")}, ("transition",)),
    variant("sweep", {"id": LABEL, "guide": LABEL,
                      "section": {"type": "array", "minItems": 1, "maxItems": 100, "items": SHAPE}}),
    variant("sheet_wall", {"id": LABEL, **PROFILE_FIELDS, "width_mm": POSITIVE, "gauge_mm": POSITIVE}),
    variant("sheet_flange", {"id": LABEL, "edge_id": INDEX, "height_mm": POSITIVE,
                             "angle_deg": {**POSITIVE, "exclusiveMaximum": 180},
                             "bend_radius_mm": POSITIVE}),
    variant("edge_round", {"id": LABEL, "edge_ids": {"type": "array", "minItems": 1, "maxItems": 100,
                                                    "uniqueItems": True, "items": INDEX},
                           "radius_mm": POSITIVE}),
    variant("edge_bevel", {"id": LABEL, "edge_ids": {"type": "array", "minItems": 1, "maxItems": 100,
                                                    "uniqueItems": True, "items": INDEX},
                           "width_mm": POSITIVE}),
    variant("repeat_around_axis", {"id": LABEL, "feature": LABEL,
                                  "axis_id": {"type": "integer", "minimum": 0},
                                  "instances": {"type": "integer", "minimum": 2, "maximum": 360},
                                  "arc_deg": {**POSITIVE, "maximum": 360}}, ("arc_deg",)),
    variant("repeat_along_vector", {"id": LABEL, "feature": LABEL, "vector": POINT3,
                                    "pitch_mm": {**POSITIVE, "maximum": 100000},
                                    "instances": {"type": "integer", "minimum": 2, "maximum": 360}}),
    variant("offset_plane", {"id": LABEL, "normal_axis": choices("X", "Y", "Z"), "distance_mm": NUMBER}),
    variant("axis_from_planes", {"id": LABEL, "plane_a_id": ENTITY_ID, "plane_b_id": ENTITY_ID}),
    variant("drilled_hole", {"id": LABEL, "face_id": ENTITY_ID, "reference_a_id": ENTITY_ID,
                             "reference_b_id": ENTITY_ID, "offsets_mm": POINT,
                             "diameter_mm": POSITIVE, "depth_mm": POSITIVE,
                             "counterbore": schema({"diameter_mm": POSITIVE, "depth_mm": POSITIVE}),
                             "countersink": schema({"diameter_mm": POSITIVE,
                                                    "angle_deg": {**POSITIVE, "exclusiveMaximum": 180}}),
                             "thread": schema({"series": {"type": "string", "pattern": "^[a-zA-Z0-9_.-]{1,31}$"},
                                               "size": {"type": "string", "pattern": "^[a-zA-Z0-9_.-]{1,31}$"},
                                               "depth_mm": POSITIVE}),
                             "reverse": BOOLEAN},
            ("diameter_mm", "depth_mm", "counterbore", "countersink", "thread", "reverse")),
    variant("hollow_body", {"id": LABEL, "wall_mm": POSITIVE, "open_faces": {**ID_SET, "minItems": 0},
                            "outward": BOOLEAN}, ("open_faces", "outward")),
    variant("draft_faces", {"id": LABEL, "faces": ID_SET, "neutral_plane_id": ENTITY_ID,
                            "angle_deg": {"type": "number", "exclusiveMinimum": -85, "exclusiveMaximum": 85}}),
    variant("sheet_bend_state", {"id": LABEL, "anchored_face": ENTITY_ID,
                                 "state": choices("flatten", "unbend", "restore"), "bending_faces": ID_SET},
            ("bending_faces",)),
    *native_geometry.STEPS,
]}}
TARGET = {"oneOf": [
    schema({"new_part": LABEL}),
    schema({"model_key": KEY, "revision": REVISION}),
]}
CHECKS = schema({"solid": BOOLEAN, "volume_mm3": POSITIVE}, ())
JOB_OPS = {"creo_execute_plan", "creo_get_job", "creo_inspect_model"}
LIVE_OP = "creo_get_current_model"
START_OPS = {"assembly": "creo_new_assembly", "sheet_metal": "creo_new_sheetmetal"}
ATTACH_OP = "creo_assemble_component"
LIBRARY_OP = "creo_inspect_udf"
LIBRARY_TOOLS = ("creo_build_scan_library", "creo_build_library_prompts")
REFERENCE_SECTIONS = {"features": "features", "faces": "surfaces", "edges": "edges",
                      "planes": "datum_planes", "axes": "datum_axes", "components": "components",
                      "surface_sets": "quilts", "bodies": "bodies", "feature_items": "feature_geometry",
                      "dimensions": "dimensions"}
BUILD_TOOLS = ("creo_build_submit", "creo_build_job", "creo_build_review", "creo_build_deliver",
               "creo_build_reference_index")


def _tool(name, description, fields=None, *, required=None, writes=False):
    return types.Tool(
        name=f"creo_{name}", description=description, inputSchema=schema(fields or {}, required),
        annotations=types.ToolAnnotations(readOnlyHint=not writes, openWorldHint=False),
    )


TOOLS = {tool.name: tool for tool in (
    _tool("build_submit", "Build or revise a native model from ordered feature steps in millimeters. "
          "Use earlier profile IDs to drive solids, and poll the returned job before using the model.",
          {"target": TARGET, "steps": STEPS, "acceptance": CHECKS}, required=("target", "steps"), writes=True),
    _tool("build_start_document", "Start a native assembly or sheet-metal document to receive later edits.",
          {"name": LABEL, "document_kind": choices(*START_OPS)}, writes=True),
    _tool("build_job", "Check whether a submitted build finished and read its saved-model evidence.",
          {"job_key": KEY}),
    _tool("build_review", "Read the last saved snapshot of a managed model, including revision and dimensions.",
          {"model_key": KEY}),
    _tool("build_reference_index", "Find feature and geometry IDs in a saved model revision before picking references.",
          {"model_key": KEY, "group": choices(*REFERENCE_SECTIONS), "page": {"type": "string", "minLength": 1},
           "page_size": {"type": "integer", "minimum": 1, "maximum": 50}},
          required=("model_key", "group")),
    _tool("build_scan_library", "Start an inspection of the prompts and variable dimensions of a local Creo UDF file.",
          {"model_key": KEY, **native_geometry.LIBRARY_FIELDS}, required=("model_key", "library")),
    _tool("build_library_prompts", "Read the reference prompts and variable dimensions from a completed UDF scan.",
          {"job_key": KEY}),
    _tool("assembly_insert_snapshot", "Insert a saved model snapshot into a managed assembly at a known revision.",
          {"assembly_key": KEY, "assembly_revision": REVISION, "source_key": KEY, "label": LABEL,
           "translation_mm": POINT3, "rotation_deg": POINT3},
          required=("assembly_key", "assembly_revision", "source_key", "label"), writes=True),
    _tool("build_deliver", "Copy a verified native build to a new absolute .prt or .asm file.",
          {"job_key": KEY, "destination": DESTINATION}, writes=True),
    _tool("inspect_active_geometry", "Read feature count and available bounding measurements directly "
          "from the model currently active in Creo."),
)}


class NativeError(Exception):
    def __init__(self, message, **details):
        super().__init__(message)
        self.details = details


@dataclass(frozen=True)
class Adapter:
    session: ClientSession
    operations: set[str]

    async def call(self, operation, arguments, *, writes=False):
        unknown = {"write_outcome": "unknown"} if writes else {}
        try:
            reply = await self.session.call_tool(operation, arguments)
        except Exception as error:
            raise NativeError("The native Creo connection did not return a result.", **unknown) from error
        if reply.isError:
            raise NativeError("Creo could not complete the native operation.", **unknown)
        data = reply.structuredContent
        if data is None:
            for content in reply.content:
                if isinstance(content, types.TextContent):
                    try:
                        data = json.loads(content.text)
                    except ValueError:
                        continue
                    break
        if not isinstance(data, dict):
            raise NativeError("Creo returned an unreadable native result.", **unknown)
        if "error" in data or data.get("ok") is False:
            details = {}
            current = data.get("current_revision")
            if type(current) is int:
                details["current_revision"] = current
            raise NativeError("Creo could not complete the native operation.", **unknown, **details)
        return data


def _entity(shape, index):
    attributes = {"name": shape.get("label", f"shape_{index}")}
    if "construction" in shape:
        attributes["construction"] = shape["construction"]
    match shape["kind"]:
        case "rectangle":
            corners = list(zip(shape["corner_a_mm"], shape["corner_b_mm"]))
            if any(a == b for a, b in corners):
                raise NativeError("A rectangle needs nonzero width and height.")
            return {"type": "rectangle", **attributes, "min": [min(c) for c in corners],
                    "max": [max(c) for c in corners]}
        case "circle":
            return {"type": "circle", **attributes, "center": shape["center_mm"],
                    "radius": shape["diameter_mm"] / 2}
        case "segment" | "centerline":
            if shape["from_mm"] == shape["to_mm"]:
                raise NativeError("A segment needs two distinct endpoints.")
            kind = "centerline" if shape["kind"] == "centerline" else "line"
            return {"type": kind, **attributes, "start": shape["from_mm"], "end": shape["to_mm"]}
        case "arc":
            if abs(shape["sweep_deg"]) < 1e-8:
                raise NativeError("A sketch arc needs a nonzero sweep.")
            return {"type": "arc", **attributes, "center": shape["center_mm"], "radius": shape["radius_mm"],
                    "start_angle": shape["start_deg"], "sweep_deg": shape["sweep_deg"]}
        case "ellipse":
            return {"type": "ellipse", **attributes, "center": shape["center_mm"],
                    "x_radius": shape["radius_x_mm"], "y_radius": shape["radius_y_mm"]}
        case "spline" | "polyline":
            points = shape["points_mm"]
            closed = shape.get("closed", False)
            if any(a == b for a, b in zip(points, points[1:])) or (closed and len(points) < 3):
                raise NativeError("Use distinct consecutive points and at least three points for a closed curve.")
            return {"type": shape["kind"], **attributes, "points": points, "closed": closed}
        case "nurbs":
            points = shape["control_points_mm"]
            degree = shape["degree"]
            if len(points) <= degree or ("weights" in shape and len(shape["weights"]) != len(points)):
                raise NativeError("A NURBS needs more control points than its degree and one weight per control point.")
            if "knots" in shape and len(shape["knots"]) != len(points) + degree + 1:
                raise NativeError("The knot count must equal the control point count plus degree plus one.")
            return {"type": "b_spline", **attributes, "degree": degree, "control_points": points,
                    **{key: shape[key] for key in ("weights", "knots") if key in shape}}


def sketch_entities(shapes):
    entities = [_entity(shape, index) for index, shape in enumerate(shapes, 1)]
    if len({entity["name"] for entity in entities}) != len(entities):
        raise NativeError("Use a unique label for each sketch entity.")
    return entities


def _profile(step, label, shapes):
    result = {"op": "sketch", "label": label, "plane": step["plane"], "offset": step.get("offset_mm", 0),
              "entities": sketch_entities(shapes)}
    if "constraints" in step:
        result["constraints"] = [{"type": row["kind"], "refs": row["references"]} for row in step["constraints"]]
    if "dimensions" in step:
        result["dimensions"] = [{"name": row["label"], "type": row["kind"], "refs": row["references"],
                                 "value": row["value"], "position": row.get("position_mm", [0, 0])}
                                for row in step["dimensions"]]
    return result


def _operations(step):
    label = step["id"]
    match step["kind"]:
        case "profile":
            return [_profile(step, label, step["shapes"])]
        case "pad":
            operation = {"op": "extrude", "label": label, "sketch": step["profile"],
                         "depth": step["length_mm"], "mode": "add"}
            if step.get("separate_body"):
                operation["new_body"] = True
            return [operation]
        case "pocket":
            return [{"op": "extrude", "label": label, "sketch": step["profile"],
                     "depth": step["depth_mm"], "direction": "negative", "mode": "cut"}]
        case "bore":
            sketch = f"cah_{label}"
            return [_profile(step, sketch, [{**step, "kind": "circle"}]),
                    {"op": "extrude", "label": label, "sketch": sketch, "depth": step["depth_mm"],
                     "direction": "negative", "mode": "cut"}]
        case "turn":
            if step["axis_from_mm"] == step["axis_to_mm"]:
                raise NativeError("The turn axis needs two distinct points in the profile plane.")
            return [{"op": "revolve", "label": label, "sketch": step["profile"], "angle": step["angle_deg"],
                     "mode": "cut" if step.get("remove_material") else "add",
                     "axis": {"kind": "sketch_points", "start_mm": step["axis_from_mm"],
                              "end_mm": step["axis_to_mm"]}}]
        case "blend":
            return [{"op": "loft", "label": label, "sections": step["profiles"],
                     "interpolation": "smooth" if step.get("transition") == "smooth" else "straight"}]
        case "sweep":
            return [{"op": "sweep", "label": label, "trajectory": step["guide"],
                     "profile": sketch_entities(step["section"])}]
        case "sheet_wall":
            return [{"op": "sheetmetal_wall", "label": label, "sketch": step["profile"],
                     "depth": step["width_mm"], "thickness": step["gauge_mm"]}]
        case "sheet_flange":
            return [{"op": "sheetmetal_flange", "label": label, "height": step["height_mm"],
                     "angle": step["angle_deg"], "radius": step["bend_radius_mm"],
                     "edge": {"kind": "edge", "id": step["edge_id"]}}]
        case "edge_round":
            return [{"op": "round", "label": label, "size": step["radius_mm"],
                     "references": [{"kind": "edge", "id": edge} for edge in step["edge_ids"]]}]
        case "edge_bevel":
            return [{"op": "chamfer", "label": label, "size": step["width_mm"],
                     "references": [{"kind": "edge", "id": edge} for edge in step["edge_ids"]]}]
        case "repeat_around_axis":
            count = step["instances"]
            arc = step.get("arc_deg", 360)
            return [{"op": "axis_pattern", "label": label, "leader": step["feature"],
                     "axis": {"kind": "axis", "id": step["axis_id"]}, "count": count,
                     "increment_deg": arc / (count if arc == 360 else count - 1)}]
        case "repeat_along_vector":
            vector = step["vector"]
            divisor = max(map(abs, vector))
            if divisor == 0:
                raise NativeError("A linear repeat needs a nonzero direction vector.")
            scaled = [value / divisor for value in vector]
            norm = hypot(*scaled)
            return [{"op": "linear_pattern", "label": label, "leader": step["feature"],
                     "direction": [value / norm for value in scaled], "spacing": step["pitch_mm"],
                     "count": step["instances"]}]
        case "offset_plane":
            return [{"op": "datum_plane", "label": label, "offset": step["distance_mm"],
                     "reference": {"kind": "datum_plane", "axis": step["normal_axis"].lower()}}]
        case "axis_from_planes":
            planes = (step["plane_a_id"], step["plane_b_id"])
            if planes[0] == planes[1]:
                raise NativeError("A datum axis needs two distinct intersecting planes.")
            return [{"op": "datum_axis", "label": label,
                     "references": [{"kind": "datum_plane", "id": plane} for plane in planes]}]
        case "drilled_hole":
            surfaces = (step["face_id"], step["reference_a_id"], step["reference_b_id"])
            if len(set(surfaces)) != len(surfaces):
                raise NativeError("A drilled hole requires three distinct planar surfaces.")
            first, second = step["offsets_mm"]
            hole = {"op": "hole", "label": label, "placement": {"kind": "surface", "id": surfaces[0]},
                    "reference1": {"kind": "surface", "id": surfaces[1]},
                    "reference2": {"kind": "surface", "id": surfaces[2]}, "offset1": first, "offset2": second,
                    "flip": step.get("reverse", False)}
            diameter, depth = step.get("diameter_mm"), step.get("depth_mm")
            options = {"counterbore", "countersink", "thread"} & step.keys()
            if len(options) > 1:
                raise NativeError("Choose only one of counterbore, countersink and standard thread.")
            if depth is not None:
                hole["depth"] = depth
            if thread := step.get("thread"):
                if diameter is not None or depth is None or thread["depth_mm"] >= depth:
                    raise NativeError("Specify a blind depth greater than the thread depth. Creo selects the drill diameter.")
                hole["standard"] = {"series": thread["series"], "size": thread["size"],
                                    "thread_depth": thread["depth_mm"]}
                return [hole]
            if diameter is None:
                raise NativeError("A plain hole needs its drill diameter.")
            hole["diameter"] = diameter
            if counterbore := step.get("counterbore"):
                if counterbore["diameter_mm"] <= diameter or (depth is not None and counterbore["depth_mm"] >= depth):
                    raise NativeError("A counterbore needs a larger diameter and shallower depth than the hole.")
                hole["counterbore"] = {"diameter": counterbore["diameter_mm"], "depth": counterbore["depth_mm"]}
            if countersink := step.get("countersink"):
                delta = countersink["diameter_mm"] - diameter
                sink_depth = delta / (2 * tan(radians(countersink["angle_deg"] / 2)))
                if delta <= 0 or (depth is not None and sink_depth >= depth):
                    raise NativeError("The countersink must be wider and shallower than the drilled hole.")
                hole["countersink"] = {"diameter": countersink["diameter_mm"], "angle": countersink["angle_deg"]}
            return [hole]
        case "hollow_body":
            return [{"op": "shell", "label": label, "thickness": step["wall_mm"], "outward": step.get("outward", False),
                     "remove_surfaces": [{"kind": "surface", "id": face} for face in step.get("open_faces", [])]}]
        case "draft_faces":
            if step["angle_deg"] == 0:
                raise NativeError("A draft needs a nonzero angle.")
            return [{"op": "draft", "label": label, "angle": step["angle_deg"],
                     "neutral_plane": {"kind": "datum_plane", "id": step["neutral_plane_id"]},
                     "surfaces": [{"kind": "surface", "id": face} for face in step["faces"]]}]
        case "sheet_bend_state":
            operation = {"flatten": "sheetmetal_flat_pattern", "unbend": "sheetmetal_unbend",
                         "restore": "sheetmetal_bend_back"}[step["state"]]
            return [{"op": operation, "label": label,
                     "fixed_surface": {"kind": "surface", "id": step["anchored_face"]},
                     "references": [{"kind": "surface", "id": face} for face in step.get("bending_faces", [])]}]
    return [native_geometry.operation(step)]


def _check_finite(value):
    if type(value) in (float, int):
        if not -float_info.max <= value <= float_info.max or not isfinite(value):
            raise NativeError("Use finite values for native modeling.")
    elif isinstance(value, dict):
        for item in value.values():
            _check_finite(item)
    elif isinstance(value, list):
        for item in value:
            _check_finite(item)


def _plan(arguments):
    _check_finite(arguments)
    target = arguments["target"]
    steps = arguments["steps"]
    kinds = {step["id"]: step["kind"] for step in steps}
    if len(kinds) != len(steps):
        raise NativeError("Each step needs a unique ID.")
    prior_profiles = set()
    prior_features = set()
    prior_steps = set()
    operations = []
    for step in steps:
        key = step["id"]
        if key.startswith("cah_"):
            raise NativeError("Step IDs beginning with cah_ are reserved for generated geometry.")
        if step["kind"] == "bore" and len(key) > 27:
            raise NativeError("Use at most 27 characters for a bore step ID.")
        references = step.get("profiles", [])
        if step["kind"] == "sweep":
            references = [step["guide"]]
        elif "profile" in step:
            references = [step["profile"]]
        for reference in references:
            if reference not in prior_profiles and (reference in kinds or "new_part" in target):
                raise NativeError(f"Step {key} must reference an earlier profile: {reference}.")
        if step["kind"] in {"repeat_around_axis", "repeat_along_vector"}:
            leader = step["feature"]
            if leader not in prior_features and (leader in kinds or "new_part" in target):
                raise NativeError(f"Step {key} must reference an earlier solid feature: {leader}.")
        if step["kind"] == "remove_features" and "new_part" in target:
            raise NativeError("Delete features from an existing, reviewed model revision.")
        for value in (*step.values(), *step.get("items", [])):
            if isinstance(value, dict) and "surface_step" in value:
                reference = value["surface_step"]
                if reference not in prior_steps and (reference in kinds or "new_part" in target):
                    raise NativeError(f"Step {key} must reference an earlier surface step: {reference}.")
                if reference in prior_steps and kinds[reference] != "fill_profile":
                    raise NativeError(
                        f"Step {key} needs a verified surface ID for {reference}. Save that operation first, "
                        "then read its quilt ID with creo_build_reference_index."
                    )
        try:
            operations.extend(_operations(step))
        except ValueError as error:
            raise NativeError(str(error)) from error
        prior_steps.add(key)
        if step["kind"] == "profile":
            prior_profiles.add(key)
        else:
            prior_features.add(key)

    payload = {"operations": operations, "response_detail": "compact"}
    if "new_part" in target:
        payload["model_name"] = target["new_part"]
    else:
        payload.update(model_id=target["model_key"], expected_revision=target["revision"])
    checks = arguments.get("acceptance", {})
    if checks:
        payload["assertions"] = {("require_solid" if key == "solid" else key): value
                                 for key, value in checks.items()}
    return payload


def _measurements(data):
    if not isinstance(data, dict):
        return None
    result = {key: data[key] for key in ("has_solid", "volume_mm3", "total_surface_area_mm2") if key in data}
    if isinstance(data.get("bounding_box_mm"), dict):
        result["envelope_mm"] = {key: data["bounding_box_mm"][key]
                                 for key in ("min", "max", "size") if key in data["bounding_box_mm"]}
        status = data.get("bounding_box_status")
        if isinstance(status, dict):
            result["envelope_measurement"] = {
                key: status[key] for key in ("basis", "measurement_method", "method_error_bound_mm", "state")
                if key in status
            }
    if isinstance(data.get("counts"), dict):
        result["entity_counts"] = {key: data["counts"][key]
                                   for key in ("features", "surfaces", "edges", "bodies", "components")
                                   if key in data["counts"]}
    return result or None


def _job(data):
    result = data.get("result")
    result = result if isinstance(result, dict) else {}
    job_key = data.get("job_id")
    if not isinstance(job_key, str):
        raise NativeError("Creo returned no build job identifier.", write_outcome="unknown")
    job = {"job_key": job_key, "model_key": data.get("model_id"), "state": data.get("status"),
           "revision": data.get("revision"), "stage": data.get("stage"),
           "verified_reopen": result.get("saved_file_reloaded_and_verified") is True}
    if isinstance(result.get("part_file"), str):
        job["saved_name"] = Path(result["part_file"]).name
    measurements = _measurements(result.get("inspection_summary"))
    if measurements:
        job["measurements"] = measurements
    return job


def _deliver(data, destination):
    job = _job(data)
    if job["state"] != "succeeded" or not job["verified_reopen"] or "saved_name" not in job:
        raise NativeError("Delivery requires a completed build with save and reopen evidence.")
    source = Path(data["result"]["part_file"])
    target = Path(destination)
    extension = re.search(r"\.(prt|asm)(?:\.\d+)?$", source.name, flags=re.IGNORECASE)
    if extension is None or not source.is_absolute() or not source.is_file():
        raise NativeError("The verified native file is unavailable for delivery.")
    if not target.is_absolute() or target.suffix.lower() != "." + extension[1].lower():
        raise NativeError("Choose an absolute destination with the matching .prt or .asm extension.")
    digest = hashlib.sha256()
    size = 0
    created = False
    try:
        with source.open("rb") as verified_file, target.open("xb") as delivery:
            created = True
            while chunk := verified_file.read(1024 * 1024):
                delivery.write(chunk)
                digest.update(chunk)
                size += len(chunk)
        expected = data["result"].get("sha256")
        if not size or (isinstance(expected, str) and expected and digest.hexdigest() != expected.lower()):
            raise NativeError("Delivered bytes do not match the saved model evidence.")
    except FileExistsError as error:
        raise NativeError("The delivery destination already exists.") from error
    except (OSError, NativeError) as error:
        if created:
            try:
                target.unlink()
            except OSError as cleanup_error:
                raise NativeError("Delivery failed and may have left an incomplete file.", destination=destination
                                  ) from cleanup_error
        if isinstance(error, NativeError):
            raise
        raise NativeError("Creo could not copy the native file to that destination.") from error
    return {"destination": str(target), "bytes": size, "sha256": digest.hexdigest(),
            "job_key": job["job_key"], "revision": job["revision"]}


async def execute(name, arguments, adapter):
    match name:
        case "creo_build_submit":
            return _job(await adapter.call("creo_execute_plan", _plan(arguments), writes=True))
        case "creo_build_start_document":
            operation = START_OPS[arguments["document_kind"]]
            if operation not in adapter.operations:
                raise NativeError("This native connection cannot start the requested document kind.")
            return _job(await adapter.call(operation, {"model_name": arguments["name"]}, writes=True))
        case "creo_build_job":
            data = await adapter.call("creo_get_job", {"job_id": arguments["job_key"], "detail": "compact"})
            return _job(data)
        case "creo_build_review":
            key = arguments["model_key"]
            data = await adapter.call("creo_inspect_model", {"model_id": key, "detail": "compact"})
            return {"model_key": key, "revision": data.get("revision"),
                    "state": data.get("status"), "measurements": _measurements(data.get("inspection", data))}
        case "creo_build_reference_index":
            group = arguments["group"]
            section = REFERENCE_SECTIONS[group]
            request = {"model_id": arguments["model_key"], "detail": "full", "section": section,
                       "limit": arguments.get("page_size", 20)}
            if "page" in arguments:
                request["cursor"] = arguments["page"]
            reply = await adapter.call("creo_inspect_model", request)
            data = reply.get("data")
            items = data.get(section, []) if isinstance(data, dict) else None
            if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
                raise NativeError("Creo did not return a native reference page.")
            fields = ("id", "feature_id", "geometry_id", "item_id", "label", "name", "type", "surface_type", "body_id",
                      "curve_type", "status", "owner_feature_id", "component_path", "path", "normal",
                      "origin", "axis", "radius_mm", "area_mm2", "distance_mm", "state", "has_geometry",
                      "quilt_id", "face_count", "closed", "feature_ids", "surface_ids", "bbox_mm",
                      "value", "symbol", "dimension_id", "dimension_type")
            return {"model_key": arguments["model_key"], "revision": reply.get("revision"), "group": group,
                    "items": [{key: item[key] for key in fields if key in item} for item in items],
                    "next_page": reply.get("next_cursor")}
        case "creo_build_scan_library":
            try:
                file_path = native_geometry.library_path(arguments["library"])
            except ValueError as error:
                raise NativeError(str(error)) from error
            request = {"model_id": arguments["model_key"], "file_path": file_path}
            if "library_variant" in arguments:
                request["instance"] = arguments["library_variant"]
            return _job(await adapter.call(LIBRARY_OP, request))
        case "creo_build_library_prompts":
            key = arguments["job_key"]
            data = await adapter.call("creo_get_job", {"job_id": key, "detail": "full",
                                                      "section": "operations_result", "limit": 1})
            state = data.get("status")
            if state != "succeeded":
                return {"job_key": key, "state": state}
            section = data.get("data")
            records = section.get("operations_result", []) if isinstance(section, dict) else []
            if not isinstance(records, list):
                raise NativeError("Creo returned an unreadable UDF scan result.")
            metadata = next((record.get("metadata") for record in records if isinstance(record, dict)
                             and record.get("op") == "udf_inspect"), None)
            if not isinstance(metadata, dict):
                raise NativeError("No UDF prompts were returned for this job.")
            result = {}
            for field, keys in (("references", ("prompt", "type")),
                                ("dimensions", ("name", "prompt", "type", "default_value"))):
                items = metadata.get(field)
                if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
                    raise NativeError("Creo returned invalid UDF metadata.")
                result[field] = [{key: item[key] for key in keys if key in item} for item in items]
            return {"job_key": key, "state": state, **result}
        case "creo_assembly_insert_snapshot":
            _check_finite(arguments)
            if arguments["assembly_key"] == arguments["source_key"]:
                raise NativeError("An assembly cannot contain itself.")
            payload = {"model_id": arguments["assembly_key"], "source_model_id": arguments["source_key"],
                       "expected_revision": arguments["assembly_revision"], "label": arguments["label"]}
            if "translation_mm" in arguments:
                payload["translation"] = arguments["translation_mm"]
            if "rotation_deg" in arguments:
                payload["rotation"] = arguments["rotation_deg"]
            return _job(await adapter.call(ATTACH_OP, payload, writes=True))
        case "creo_build_deliver":
            data = await adapter.call("creo_get_job", {"job_id": arguments["job_key"], "detail": "compact"})
            return await asyncio.to_thread(_deliver, data, arguments["destination"])
        case "creo_inspect_active_geometry":
            data = await adapter.call(LIVE_OP, {})
            model = data.get("model")
            if not isinstance(model, dict):
                raise NativeError("Creo did not return an active model.")
            result = {"model_type": model.get("type"), "feature_count": model.get("feature_count")}
            outline = model.get("outline")
            if isinstance(outline, dict):
                result["envelope_native_units"] = {
                    name: {key: box[key] for key in ("min", "max", "size") if key in box}
                    for name, box in outline.items()
                    if name in {"stored", "computed"} and isinstance(box, dict) and box.get("status") == 0
                }
            return result
