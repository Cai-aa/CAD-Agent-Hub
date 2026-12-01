"""Typed Creo workflows that use an available native modeling connection."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from .catalog import BOOLEAN, DESTINATION, INDEX, NUMBER, POSITIVE, STRING, choices, schema
from .native import NativeError, SHAPE, _check_finite, _job, _tool, sketch_entities
from .native_schema import ENTITY_ID, KEY, LABEL, POINT, POINT3, REVISION
from .workflow import array


EDIT = {"model_key": KEY, "revision": REVISION}
LABEL_OR_ID = {"oneOf": [LABEL, ENTITY_ID]}
PLANE = choices("XY", "XZ", "YZ")
RATIO = {"type": "number", "minimum": 0, "maximum": 1}
COLOR = {**POINT3, "items": RATIO}
TEXT = {"type": "string", "maxLength": 8192}
IDENTITY_KEY = {"type": "string", "pattern": "^[a-zA-Z0-9_-]{8,80}$"}
POSITIVE_ID = {**ENTITY_ID, "minimum": 1}
CURVE = schema({"type": choices("curve", "edge"), "id": POSITIVE_ID})
QUILT_SET = array(POSITIVE_ID, maximum=8, unique=True)
AIRFOIL = {
    "chord_mm": POSITIVE, "thickness_ratio": {"type": "number", "minimum": 0.01, "maximum": 0.4},
    "twist_deg": {"type": "number", "minimum": -180, "maximum": 180},
    "origin_mm": POINT, "pivot_fraction": RATIO,
}
AIRFOIL_REQUIRED = ("chord_mm",)
REFERENCE = schema({"type": choices("plane", "face", "edge", "axis", "frame", "point"), "id": POSITIVE_ID})
SIDE = choices("yellow", "red", "none")
CONSTRAINT = schema({
    "relation": choices("mate", "align", "mate_offset", "align_offset", "insert", "csys"),
    "assembly_reference": REFERENCE, "part_reference": REFERENCE,
    "sibling": LABEL_OR_ID, "offset_mm": NUMBER, "assembly_side": SIDE, "part_side": SIDE,
}, ("relation", "assembly_reference", "part_reference"))
CONSTRAINTS = array(CONSTRAINT, maximum=20)
PLACEMENT = schema({
    "label": LABEL, "source_key": KEY, "position_mm": POINT3, "angles_deg": POINT3, "constraints": CONSTRAINTS,
}, ("label", "source_key"))
LAYOUT_COMPONENT = schema({"occurrence": {"oneOf": [STRING, array(POSITIVE_ID, maximum=64)]},
                           "label": LABEL, "source_key": KEY})
LAYOUT_ITEM = schema({"component": LABEL, "id": POSITIVE_ID,
                      "type": choices("plane", "face", "edge", "axis", "frame", "point"), "side": SIDE},
                     ("id", "type"))
LAYOUT_REFERENCE = schema({"source": LAYOUT_ITEM, "target": LAYOUT_ITEM})
PAINT = schema({"family": {**LABEL, "maxLength": 28}, "components": array(LABEL_OR_ID, maximum=200, unique=True),
                "rgb": COLOR})


@dataclass(frozen=True)
class Route:
    tool: object
    operation: str


def _route(name, description, operation, fields, optional=(), *, write=True):
    required = tuple(key for key in fields if key not in optional)
    return Route(_tool(name, description, fields, required=required, writes=write), operation)


ROUTES = (
    _route("inspect_native_connection", "Probe whether the native modeling connection can attach to the running Creo session.",
           "creo_session_status", {}, write=False),
    _route("sketch_replace_curves", "Replace the geometry in a managed sketch while preserving its feature ID.",
           "creo_update_sketch_geometry", {**EDIT, "sketch": LABEL, "shapes": array(SHAPE),
                                          "tolerance_mm": POSITIVE}, ("tolerance_mm",)),
    _route("feature_group_range", "Group a contiguous range of native features in the saved model.",
           "creo_group_features", {**EDIT, "label": LABEL, "features": array(LABEL_OR_ID, unique=True),
                                   "include_intervening": BOOLEAN, "include_support": BOOLEAN},
           ("include_intervening", "include_support")),
    _route("feature_move_in_tree", "Move managed features before or after an explicit feature anchor.",
           "creo_reorder_features", {**EDIT, "features": array(LABEL_OR_ID, unique=True), "anchor": LABEL_OR_ID,
                                     "position": choices("before", "after")}),
    _route("feature_reposition_copy", "Change the translation and rotation of an existing copied geometry feature.",
           "creo_set_geometry_transform", {**EDIT, "feature": LABEL, "position_mm": POINT3, "angles_deg": POINT3}),
    _route("airfoil_add_section", "Create a native symmetric airfoil section. Specify its chord and thickness ratio.",
           "creo_create_airfoil_section", {**EDIT, "label": LABEL, "plane": PLANE, "offset_mm": NUMBER,
                                           "section": schema(AIRFOIL, AIRFOIL_REQUIRED)},
           ("plane", "offset_mm")),
    _route("airfoil_update_section", "Change an existing symmetric airfoil section while retaining its feature.",
           "creo_set_airfoil_parameters", {**EDIT, "sketch": LABEL,
                                           "changes": {**schema(AIRFOIL, ()), "minProperties": 1}}),
    _route("airfoil_build_blade", "Create a native blade through ordered symmetric sections with independent chord and twist.",
           "creo_new_airfoil_blade", {"name": LABEL, "label": LABEL,
                                     "sections": array(schema({**AIRFOIL, "station_mm": NUMBER},
                                                              ("chord_mm", "station_mm")), minimum=2, maximum=20),
                                     "interpolation": choices("ruled", "smooth")}, ("label", "interpolation")),
    _route("surface_blend_sections", "Create an open quilt through ordered sketch or curve sections and optional guides.",
           "creo_surface_loft", {**EDIT, "label": LABEL,
                                 "sections": array({"oneOf": [LABEL_OR_ID, CURVE]}, minimum=2, maximum=32, unique=True),
                                 "guides": array({"oneOf": [LABEL_OR_ID, CURVE]}, minimum=2, maximum=8, unique=True),
                                 "tangent_ends": array(choices("start", "end"), maximum=2, unique=True)},
           ("guides", "tangent_ends")),
    _route("surface_fill_boundary", "Fill one closed, non-planar chain of existing curves or edges.",
           "creo_execute_plan", {**EDIT, "label": LABEL,
                                 "boundary": array(CURVE, minimum=3, maximum=200, unique=True)}),
    _route("surface_round_join", "Round the shared edge between two faces belonging to one quilt.",
           "creo_surface_round", {**EDIT, "label": LABEL, "quilt_id": POSITIVE_ID,
                                   "face_a_id": POSITIVE_ID, "face_b_id": POSITIVE_ID, "radius_mm": POSITIVE}),
    _route("surface_review_seams", "Measure area, seam continuity, gaps and open edges of one or more quilts.",
           "creo_measure_surface_group", {"model_key": KEY, "quilt_ids": QUILT_SET,
                                          "tolerance_mm": POSITIVE, "search_gap_mm": POSITIVE},
           ("tolerance_mm", "search_gap_mm"), write=False),
    _route("surface_sample_curvature", "Measure one or two quilt faces and check tangency across their shared edge.",
           "creo_measure_surface_curvature", {"model_key": KEY, "quilt_id": POSITIVE_ID,
                                              "face_ids": array(POSITIVE_ID, maximum=2, unique=True),
                                              "samples_per_direction": {"type": "integer", "minimum": 3, "maximum": 25},
                                              "include_points": BOOLEAN},
           ("samples_per_direction", "include_points"), write=False),
    _route("sheet_create_planar_base", "Create a dimensioned rectangular sheet-metal base wall with a chosen material side.",
           "creo_sheetmetal_planar_wall", {**EDIT, "label": LABEL, "length_mm": POSITIVE, "width_mm": POSITIVE,
                                          "thickness_mm": POSITIVE, "plane": PLANE, "material_side": choices("front", "back"),
                                          "origin_mm": POINT3}, ("plane", "material_side", "origin_mm")),
    _route("sheet_resize_planar_base", "Drive the two native sketch dimensions of an existing rectangular base wall.",
           "creo_resize_sheetmetal_planar_wall", {**EDIT, "feature": LABEL, "length_mm": POSITIVE, "width_mm": POSITIVE}),
    _route("assembly_insert_batch", "Insert ordered saved component snapshots in one verified native assembly job.",
           "creo_execute_plan", {**EDIT, "components": array(PLACEMENT, maximum=100)}),
    _route("assembly_update_constraints", "Replace a managed occurrence's placement constraints and verify the saved assembly.",
           "creo_component_constraints", {**EDIT, "occurrence": LABEL_OR_ID, "constraints": CONSTRAINTS}),
    _route("assembly_remove_occurrence", "Remove one managed assembly occurrence while preserving its source file.",
           "creo_remove_component", {**EDIT, "occurrence": LABEL_OR_ID}),
    _route("assembly_capture_layout", "Capture a paginated snapshot of an open assembly's occurrences and constraints.",
           "creo_inspect_session_assembly", {"assembly": STRING, "page_size": {**INDEX, "maximum": 50}, "page": STRING},
           ("page_size", "page"), write=False),
    _route("assembly_rebuild_layout", "Recreate a captured assembly layout using explicit component and geometry mappings.",
           "creo_plan_assembly_rebuild", {**EDIT, "snapshot_key": KEY,
                                          "components": array(LAYOUT_COMPONENT, maximum=100),
                                          "references": array(LAYOUT_REFERENCE, minimum=0, maximum=200)}),
    _route("assembly_color_components", "Preview or apply RGB component colors by explicit group without editing source parts.",
           "creo_recolor_assembly", {**EDIT, "groups": array(PAINT, maximum=50),
                                      "preview": BOOLEAN, "capture_current_colors": BOOLEAN},
           ("preview", "capture_current_colors")),
    _route("drawing_start_native", "Create a managed native Creo drawing for a saved part or sheet-metal snapshot.",
           "creo_new_drawing", {"name": LABEL, "source_key": KEY, "width_mm": POSITIVE, "height_mm": POSITIVE},
           ("width_mm", "height_mm")),
    _route("drawing_attach_saved_model", "Attach a saved model snapshot to a managed drawing.",
           "creo_execute_plan", {**EDIT, "label": LABEL, "source_key": KEY}),
    _route("drawing_place_native_view", "Place a general model view in a managed drawing.",
           "creo_drawing_view", {**EDIT, "label": LABEL, "position_mm": POINT, "sheet": INDEX, "scale": POSITIVE,
                                 "orientation": choices("front", "back", "top", "bottom", "left", "right", "isometric"),
                                 "source_label": LABEL}, ("sheet", "scale", "orientation", "source_label")),
    _route("drawing_project_native_view", "Project a managed drawing view onto its parent's sheet.",
           "creo_drawing_projection", {**EDIT, "label": LABEL, "position_mm": POINT, "parent": LABEL_OR_ID}),
    _route("drawing_build_table", "Create an editable native drawing table with explicit cell content and sizes.",
           "creo_drawing_table", {**EDIT, "label": LABEL, "sheet": INDEX, "position_mm": POINT,
                                    "columns_mm": array(POSITIVE, maximum=25), "row_height_mm": POSITIVE,
                                    "cells": array(array(TEXT, maximum=25), maximum=100)}, ("row_height_mm",)),
    _route("drawing_edit_table_cell", "Update a cell in an existing managed drawing table.",
           "creo_drawing_table_cell", {**EDIT, "table": LABEL_OR_ID, "row": INDEX, "column": INDEX, "text": TEXT}),
    _route("drawing_show_model_dimension", "Display an existing driving model dimension on one managed drawing view.",
           "creo_drawing_dimension", {**EDIT, "label": LABEL, "view": LABEL_OR_ID, "dimension_id": ENTITY_ID,
                                        "position_mm": POINT}, ("position_mm",)),
    _route("drawing_remove_item", "Remove an explicit native drawing view, note, table or displayed dimension.",
           "creo_drawing_delete", {**EDIT, "item_type": choices("view", "note", "table", "dimension"), "item": LABEL_OR_ID}),
    _route("document_review_copy_source", "Inspect an existing model file before creating a separate managed copy.",
           "creo_adopt_file", {"source": STRING}, write=False),
    _route("document_create_editable_copy", "Create a managed working copy from a reviewed native source file.",
           "creo_adopt_file", {"source": STRING, "review_token": STRING, "request_key": IDENTITY_KEY}),
    _route("document_review_editable_copy", "Read a working-copy job and retrieve the model key for later edits.",
           "creo_get_job", {"job_key": KEY}, write=False),
    _route("build_export_native_result", "Export a saved managed model, including STL or a complete assembly bundle.",
           "creo_export_model", {"model_key": KEY, "format": choices("step", "iges", "stl", "jpeg", "pdf", "native_bundle"),
                                 "stl_chord_mm": POSITIVE, "stl_angle_control": RATIO},
           ("stl_chord_mm", "stl_angle_control")),
    _route("build_deliver_export", "Copy a verified native export, or package a complete assembly as a new ZIP file.",
           "creo_get_job", {"job_key": KEY, "destination": DESTINATION}),
)

TOOL_ROUTES = {route.tool.name: route for route in ROUTES}
TOOLS = {name: route.tool for name, route in TOOL_ROUTES.items()}


def _pick(args, **fields):
    return {backend: args[public] for backend, public in fields.items() if public in args}


def _airfoil(section):
    return _pick(section, chord="chord_mm", offset="station_mm", thickness_ratio="thickness_ratio",
                 twist_deg="twist_deg", origin="origin_mm", pivot_fraction="pivot_fraction")


def _ref(item):
    kind = {"plane": "datum_plane", "face": "surface", "frame": "csys"}.get(item["type"], item["type"])
    return {"kind": kind, "id": item["id"]}


def _quilt(quilt_id):
    return {"kind": "quilt", "id": quilt_id}


def _constraints(rows):
    return [
        {"type": row["relation"], "assembly_reference": _ref(row["assembly_reference"]),
         "component_reference": _ref(row["part_reference"]),
         **_pick(row, assembly_component="sibling", offset="offset_mm", assembly_side="assembly_side",
                 component_side="part_side")}
        for row in rows
    ]


def _batch(args):
    components = args["components"]
    labels = [component["label"] for component in components]
    if len(set(labels)) != len(labels):
        raise NativeError("Each occurrence in a batch needs a unique label.")
    prior = set()
    operations = []
    for component in components:
        label = component["label"]
        if component["source_key"] == args["model_key"]:
            raise NativeError("An assembly cannot contain itself.")
        rows = component.get("constraints", [])
        for row in rows:
            sibling = row.get("sibling")
            if isinstance(sibling, str) and sibling in labels and sibling not in prior:
                raise NativeError(f"Occurrence {label} references an occurrence that has not been placed: {sibling}.")
        operations.append({"op": "assemble_component", "label": label, "source_model_id": component["source_key"],
                           "placement": "constraints" if rows else "fixed", "constraints": _constraints(rows),
                           **_pick(component, translation="position_mm", rotation="angles_deg")})
        prior.add(label)
    return operations


def _mapped_reference(item):
    return {"component": item.get("component"), "item_type": _ref(item)["kind"],
            "item_id": item["id"], **_pick(item, side="side")}


async def _rebuild(args, adapter, target):
    mappings = [
        {"occurrence": row["occurrence"], "label": row["label"], "source_model_id": row["source_key"]}
        for row in args["components"]
    ]
    refs = [
        {"source": _mapped_reference(row["source"]), "target": _ref(row["target"]),
         **_pick(row["target"], target_component="component", target_side="side")}
        for row in args["references"]
    ]
    plan = await adapter.call("creo_plan_assembly_rebuild", {
        "snapshot_id": args["snapshot_key"], "component_mapping": mappings, "reference_mapping": refs,
    })
    operations = plan.get("operations")
    if (not isinstance(operations, list) or not 1 <= len(operations) <= 200
        or any(not isinstance(op, dict) or op.get("op") not in {"assemble_component", "component_constraints"}
               or op.get("source_model_id") == args["model_key"] for op in operations)):
        raise NativeError("The assembly snapshot did not produce a safe, executable placement plan.")
    return _job(await adapter.call("creo_execute_plan",
                                   {**target, "operations": operations, "response_detail": "compact"}, writes=True))


def _call_args(tool, args):
    match tool:
        case "creo_inspect_native_connection":
            return {}
        case "creo_sketch_replace_curves":
            if any(shape["kind"] == "nurbs" for shape in args["shapes"]):
                raise NativeError("Create exact NURBS in a new sketch; existing exact NURBS cannot be replaced in place.")
            return {"sketch": args["sketch"], "entities": sketch_entities(args["shapes"]),
                    **_pick(args, geometry_tolerance_mm="tolerance_mm")}
        case "creo_feature_group_range":
            return _pick(args, label="label", features="features", include_between="include_intervening",
                         include_support_planes="include_support")
        case "creo_feature_move_in_tree":
            if args["anchor"] in args["features"]:
                raise NativeError("The feature anchor must be outside the moved range.")
            return {"features": args["features"], args["position"]: args["anchor"]}
        case "creo_feature_reposition_copy":
            return _pick(args, feature="feature", translation="position_mm", rotation="angles_deg")
        case "creo_airfoil_add_section":
            return {"profile": _airfoil(args["section"]), **_pick(args, label="label", plane="plane", offset="offset_mm")}
        case "creo_airfoil_update_section":
            return {"sketch": args["sketch"], "values": _airfoil(args["changes"])}
        case "creo_airfoil_build_blade":
            sections = [_airfoil(section) for section in args["sections"]]
            if any(a["offset"] >= b["offset"] for a, b in zip(sections, sections[1:])):
                raise NativeError("Use strictly increasing blade station coordinates.")
            return {"stations": sections, "interpolation": "straight" if args.get("interpolation") == "ruled" else "smooth",
                    **_pick(args, model_name="name", label="label")}
        case "creo_surface_blend_sections":
            sections = args["sections"]
            return {"label": args["label"], "sections": [_ref(item) if isinstance(item, dict) else item for item in sections],
                    "interpolation": "straight" if len(sections) == 2 else "smooth",
                    **({"guides": [_ref(item) if isinstance(item, dict) else item for item in args["guides"]]}
                       if "guides" in args else {}),
                    **({"boundary_conditions": [{"boundary": "first_section" if end == "start" else "last_section",
                                                 "condition": "tangent"} for end in args["tangent_ends"]]}
                       if "tangent_ends" in args else {})}
        case "creo_surface_fill_boundary":
            return {"operations": [{"op": "surface_boundary_fill", "label": args["label"],
                                    "boundary": [_ref(item) for item in args["boundary"]]}],
                    "response_detail": "compact"}
        case "creo_surface_round_join":
            if args["face_a_id"] == args["face_b_id"]:
                raise NativeError("Specify two distinct faces for a quilt round.")
            return {"label": args["label"], "target": _quilt(args["quilt_id"]), "radius": args["radius_mm"],
                    "references": [{"surfaces": [{"kind": "surface", "id": args[key]}
                                                 for key in ("face_a_id", "face_b_id")]}]}
        case "creo_surface_review_seams":
            return {"references": [_quilt(value) for value in args["quilt_ids"]],
                    **_pick(args, tolerance_mm="tolerance_mm", gap_search_mm="search_gap_mm")}
        case "creo_surface_sample_curvature":
            return {"target": _quilt(args["quilt_id"]),
                    "faces": [{"kind": "surface", "id": value} for value in args["face_ids"]],
                    **_pick(args, samples_per_direction="samples_per_direction", include_samples="include_points")}
        case "creo_sheet_create_planar_base":
            return {"direction": "negative" if args.get("material_side") == "back" else "positive",
                    **_pick(args, label="label", length="length_mm", width="width_mm", thickness="thickness_mm",
                            plane="plane", origin="origin_mm")}
        case "creo_sheet_resize_planar_base":
            return _pick(args, feature="feature", length="length_mm", width="width_mm")
        case "creo_assembly_insert_batch":
            return {"operations": _batch(args), "response_detail": "compact"}
        case "creo_assembly_update_constraints":
            return {"component": args["occurrence"], "constraints": _constraints(args["constraints"])}
        case "creo_assembly_remove_occurrence":
            return {"component": args["occurrence"]}
        case "creo_assembly_capture_layout":
            return _pick(args, name="assembly", limit="page_size", cursor="page")
        case "creo_assembly_color_components":
            groups = args["groups"]
            families = {row["family"]: row["components"] for row in groups}
            if len(families) != len(groups):
                raise NativeError("Each appearance group needs a unique name.")
            return {"families": families, "palette": {row["family"]: row["rgb"] for row in groups},
                    **_pick(args, dry_run="preview", refresh_baseline="capture_current_colors")}
        case "creo_drawing_start_native":
            return _pick(args, model_name="name", source_model_id="source_key", width="width_mm", height="height_mm")
        case "creo_drawing_attach_saved_model":
            return {"operations": [{"op": "drawing_model", "label": args["label"],
                                    "source_model_id": args["source_key"]}], "response_detail": "compact"}
        case "creo_drawing_place_native_view":
            return _pick(args, label="label", position="position_mm", sheet="sheet", scale="scale",
                         orientation="orientation", model="source_label")
        case "creo_drawing_project_native_view":
            return _pick(args, label="label", position="position_mm", parent="parent")
        case "creo_drawing_build_table":
            if any(len(row) != len(args["columns_mm"]) for row in args["cells"]):
                raise NativeError("Every table row must supply one cell for each column.")
            return _pick(args, label="label", sheet="sheet", position="position_mm",
                         columns="columns_mm", row_height="row_height_mm", cells="cells")
        case "creo_drawing_edit_table_cell":
            return _pick(args, table="table", row="row", column="column", text="text")
        case "creo_drawing_show_model_dimension":
            return _pick(args, label="label", view="view", dimension_id="dimension_id", position="position_mm")
        case "creo_drawing_remove_item":
            return _pick(args, kind="item_type", target="item")
        case "creo_document_review_copy_source" | "creo_document_create_editable_copy":
            return {"file_path": args["source"], "mode": "apply" if "review_token" in args else "inspect",
                    **_pick(args, evidence_token="review_token", idempotency_key="request_key")}
        case "creo_build_export_native_result":
            options = _pick(args, chord_height_mm="stl_chord_mm", angle_control="stl_angle_control")
            if options and args["format"] != "stl":
                raise NativeError("Tessellation options apply only to STL exports.")
            if not options:
                return {"format": args["format"]}
            return {"format": "stl", "stl_options": options}
    raise NativeError("Unknown native Creo workflow.")


def _export_file(root, value):
    if not isinstance(value, str):
        raise NativeError("The native export did not provide a verified output path.")
    path = Path(value)
    if (not path.is_absolute() or path.is_symlink() or not path.is_file()
        or not path.resolve().is_relative_to(root) or path.stat().st_size <= 0):
        raise NativeError("The native export artifact is missing or outside its job output directory.")
    return path.resolve()


def _copy_export(data, destination):
    target = Path(destination)
    if not target.is_absolute() or not target.parent.is_dir() or target.exists():
        raise NativeError("Choose a new absolute export filename in an existing directory.")
    result = data.get("result")
    if data.get("status") != "succeeded" or not isinstance(result, dict):
        raise NativeError("Wait for a successful native export job before delivery.")
    folder = data.get("output_directory")
    if not isinstance(folder, str) or not Path(folder).is_absolute():
        raise NativeError("The native job did not provide an absolute output directory.")
    root = Path(folder).resolve()
    candidates = [record for record in result.get("operations", [])
                  if isinstance(record, dict) and record.get("op") == "export" and record.get("succeeded") is True]
    if len(candidates) != 1:
        raise NativeError("Delivery requires a completed job with exactly one verified export.")
    record = candidates[0]
    bundle = result.get("native_bundle")
    created = False
    try:
        if record.get("format") == "native_bundle":
            if target.suffix.lower() != ".zip" or not isinstance(bundle, dict) or not bundle.get("complete"):
                raise NativeError("A complete native assembly export requires a .zip destination.")
            manifest_path = _export_file(root, bundle.get("manifest"))
            if manifest_path.stat().st_size > 32768:
                raise NativeError("The export manifest exceeds its expected size.")
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not manifest.get("complete") or manifest.get("unresolved_references"):
                raise NativeError("The native assembly export has unresolved references.")
            files = manifest.get("files", [])
            names = {entry["path"].casefold() for entry in files}
            if not files or len(names) != len(files) or manifest["root"].casefold() not in names:
                raise NativeError("The native assembly file list is incomplete or ambiguous.")
            with ZipFile(target, "x", compression=ZIP_DEFLATED) as archive:
                created = True
                for entry in files:
                    name = entry["path"]
                    if (not re.fullmatch(r"[a-z][a-z0-9_-]{0,30}\.(prt|asm|drw)", name, re.I)
                        or entry.get("status") != "copied"):
                        raise NativeError("The native assembly contains an invalid file entry.")
                    source = _export_file(root, str(manifest_path.parent / name))
                    with source.open("rb") as reader, archive.open(name, "w") as output:
                        digest = _copy_hashed(reader, output)
                    if digest != entry["sha256"]:
                        raise NativeError(f"The native assembly file changed during delivery: {name}.")
        else:
            source = _export_file(root, record.get("file"))
            if source.suffix.lower() != target.suffix.lower():
                raise NativeError(f"Use the {source.suffix} extension returned by the native export.")
            with source.open("rb") as reader, target.open("xb") as output:
                created = True
                _copy_hashed(reader, output)
    except (OSError, ValueError, KeyError, TypeError, NativeError) as error:
        if created:
            target.unlink(missing_ok=True)
        if isinstance(error, NativeError):
            raise
        raise NativeError("The native export could not be delivered.") from error
    return {"destination": str(target), "bytes": target.stat().st_size,
            "job_key": data.get("job_id"), "file_verified": True}


def _copy_hashed(source, destination):
    digest = hashlib.sha256()
    while chunk := source.read(1024 * 1024):
        destination.write(chunk)
        digest.update(chunk)
    return digest.hexdigest()


async def execute(tool, args, adapter):
    _check_finite(args)
    target = _pick(args, model_id="model_key", expected_revision="revision")
    if tool == "creo_assembly_rebuild_layout":
        return await _rebuild(args, adapter, target)
    if tool == "creo_build_deliver_export":
        data = await adapter.call("creo_get_job", {"job_id": args["job_key"], "detail": "full"})
        return await asyncio.to_thread(_copy_export, data, args["destination"])
    if tool == "creo_document_review_editable_copy":
        data = await adapter.call("creo_get_job", {"job_id": args["job_key"], "detail": "full"})
        rows = data.get("items")
        if data.get("kind") != "adoption_file" or not isinstance(rows, list):
            raise NativeError("This job is not a working-copy operation.")
        return {"job_key": args["job_key"], "state": data.get("status"), "copies": [
            {"model_key": row.get("model_id"), "revision": row.get("revision"), "state": row.get("status")}
            for row in rows if isinstance(row, dict)
        ]}
    route = TOOL_ROUTES[tool]
    writes = not route.tool.annotations.readOnlyHint and not args.get("preview", False)
    payload = {**target, **_call_args(tool, args)}
    data = await adapter.call(route.operation, payload, writes=writes)
    if writes and isinstance(data.get("job_id"), str):
        return _job(data)
    if writes:
        raise NativeError("Creo returned no native job identifier.", write_outcome="unknown")
    if tool == "creo_document_review_copy_source" and "evidence_token" in data:
        data = {**data}
        data["review_token"] = data.pop("evidence_token")
    if tool == "creo_assembly_capture_layout" and "snapshot_id" in data:
        data = {**data}
        data["snapshot_key"] = data.pop("snapshot_id")
    if tool == "creo_inspect_native_connection":
        return {key: data[key] for key in ("connected", "connection_state", "stage", "state", "toolkit_code", "message")
                if key in data}
    return data
