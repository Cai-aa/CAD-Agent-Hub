# -*- coding: utf-8 -*-
"""Extended Siemens NX CAM cutting-tool, standard operation, and NC G-code workflows."""

from __future__ import print_function

import math
import os
import re


_CANONICAL_TOOL_TYPES = {
    "end_mill": "end_mill",
    "flat_end_mill": "end_mill",
    "mill": "end_mill",
    "ball_mill": "ball_mill",
    "ball_end_mill": "ball_mill",
    "bull_nose": "bull_nose",
    "bull_nose_mill": "bull_nose",
    "corner_radius_mill": "bull_nose",
    "face_mill": "face_mill",
    "chamfer_mill": "chamfer_mill",
    "drill": "drill",
    "twist_drill": "drill",
    "std_drill": "drill",
    "spot_drill": "spot_drill",
    "center_drill": "spot_drill",
}

_TOOL_TEMPLATE_CANDIDATES = {
    "end_mill": [
        ("mill_planar", "MILL"),
        ("mill_contour", "MILL"),
    ],
    "ball_mill": [
        ("mill_contour", "BALL_MILL"),
        ("mill_planar", "BALL_MILL"),
        ("mill_planar", "MILL"),
    ],
    "bull_nose": [
        ("mill_planar", "MILL"),
        ("mill_contour", "MILL"),
    ],
    "face_mill": [
        ("mill_planar", "FACE_MILL"),
        ("mill_planar", "MILL"),
    ],
    "chamfer_mill": [
        ("mill_planar", "CHAMFER_MILL"),
        ("mill_planar", "MILL"),
    ],
    "drill": [
        ("hole_making", "STD_DRILL"),
        ("hole_making", "DRILL"),
        ("drill", "DRILL"),
        ("drill", "STD_DRILL"),
    ],
    "spot_drill": [
        ("hole_making", "SPOT_DRILL"),
        ("hole_making", "STD_DRILL"),
        ("drill", "SPOT_DRILL"),
        ("drill", "DRILL"),
    ],
}

_CANONICAL_OPERATION_TYPES = {
    "cavity_mill": "cavity_mill",
    "cavity_milling": "cavity_mill",
    "planar_mill": "planar_mill",
    "planar_milling": "planar_mill",
    "face_mill": "planar_mill",
    "face_milling": "planar_mill",
    "fixed_contour": "fixed_contour",
    "surface_contour": "fixed_contour",
    "contour_area": "fixed_contour",
    "zlevel_profile": "zlevel_profile",
    "z_level_profile": "zlevel_profile",
    "drilling": "drilling",
    "drill": "drilling",
    "peck_drilling": "peck_drilling",
    "deep_hole_drilling": "peck_drilling",
}

_OPERATION_TEMPLATE_CANDIDATES = {
    "cavity_mill": [
        ("mill_contour", "CAVITY_MILL"),
        ("mill_planar", "CAVITY_MILL"),
    ],
    "planar_mill": [
        ("mill_planar", "FACE_MILLING_AREA"),
        ("mill_planar", "FACE_MILLING"),
        ("mill_planar", "PLANAR_MILL"),
        ("mill_planar", "FLOOR_WALL"),
    ],
    "fixed_contour": [
        ("mill_contour", "FIXED_CONTOUR"),
        ("mill_contour", "CONTOUR_AREA"),
        ("mill_contour", "ZLEVEL_PROFILE"),
    ],
    "zlevel_profile": [
        ("mill_contour", "ZLEVEL_PROFILE"),
        ("mill_contour", "FIXED_CONTOUR"),
    ],
    "drilling": [
        ("hole_making", "DRILLING"),
        ("drill", "DRILLING"),
    ],
    "peck_drilling": [
        ("hole_making", "DEEP_HOLE_DRILLING"),
        ("hole_making", "DRILLING"),
        ("drill", "PECK_DRILLING"),
        ("drill", "DRILLING"),
    ],
}


def _finite_number(name, value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("%s must be a finite number" % name)
    return number


def _positive_number(name, value):
    number = _finite_number(name, value)
    if number <= 0.0:
        raise ValueError("%s must be greater than zero" % name)
    return number


def _non_negative_number(name, value):
    number = _finite_number(name, value)
    if number < 0.0:
        raise ValueError("%s must not be negative" % name)
    return number


def normalize_tool_type(raw_tool_type):
    token = str(raw_tool_type or "end_mill").strip().lower().replace("-", "_").replace(" ", "_")
    canonical = _CANONICAL_TOOL_TYPES.get(token)
    if canonical is None:
        raise ValueError(
            "tool_type must be one of: end_mill, ball_mill, bull_nose, face_mill, chamfer_mill, drill, spot_drill"
        )
    return canonical


def normalize_operation_type(raw_operation_type):
    token = str(raw_operation_type or "").strip().lower().replace("-", "_").replace(" ", "_")
    canonical = _CANONICAL_OPERATION_TYPES.get(token)
    if canonical is None:
        raise ValueError(
            "operation_type must be one of: cavity_mill, planar_mill, fixed_contour, zlevel_profile, drilling, peck_drilling"
        )
    return canonical


def _resolve_tool_template(session, cam, canonical_tool_type):
    candidates = _TOOL_TEMPLATE_CANDIDATES[canonical_tool_type]
    cam_session = getattr(session, "CAMSession", None)
    if cam_session is None or not hasattr(cam_session, "GetTemplateTypes"):
        return candidates[0]
    try:
        available_types = list(cam_session.GetTemplateTypes())
    except Exception:
        return candidates[0]
    if not available_types:
        return candidates[0]
    tool_subtype_enum = getattr(
        getattr(cam, "CAMSession", None),
        "ObjectSubtype",
        None,
    )
    tool_enum = getattr(tool_subtype_enum, "Tool", None) if tool_subtype_enum is not None else None
    for template_type, template_subtype in candidates:
        if template_type not in available_types:
            continue
        if tool_enum is None or not hasattr(cam_session, "GetTemplateSubtypes"):
            return (template_type, template_subtype)
        try:
            subtypes = list(cam_session.GetTemplateSubtypes(template_type, tool_enum))
        except Exception:
            return (template_type, template_subtype)
        if not subtypes or template_subtype in subtypes:
            return (template_type, template_subtype)
    return candidates[0]


def _resolve_operation_template(session, cam, canonical_op_type):
    candidates = _OPERATION_TEMPLATE_CANDIDATES[canonical_op_type]
    cam_session = getattr(session, "CAMSession", None)
    if cam_session is None or not hasattr(cam_session, "GetTemplateTypes"):
        raise RuntimeError("NX CAMSession is not initialized; call initialize_cam_setup first")
    available_types = list(cam_session.GetTemplateTypes())
    op_enum = cam.CAMSession.ObjectSubtype.Operation
    checked = []
    for template_type, template_subtype in candidates:
        checked.append("%s/%s" % (template_type, template_subtype))
        if template_type not in available_types:
            continue
        subtypes = list(cam_session.GetTemplateSubtypes(template_type, op_enum))
        if template_subtype in subtypes:
            return (template_type, template_subtype)
    raise ValueError(
        "No matching NX CAM operation template found for %s (checked: %s; available types: %s)"
        % (canonical_op_type, ", ".join(checked), ", ".join(available_types))
    )


def _create_tool_builder_for_type(setup, tool, canonical_tool_type):
    groups = setup.CAMGroupCollection
    if canonical_tool_type == "spot_drill":
        method_names = (
            "CreateDrillSpotToolBuilder",
            "CreateDrillStdToolBuilder",
            "CreateHoleDrillingToolBuilder",
            "CreateMillToolBuilder",
        )
    elif canonical_tool_type == "drill":
        method_names = (
            "CreateDrillStdToolBuilder",
            "CreateHoleDrillingToolBuilder",
            "CreateMillToolBuilder",
        )
    elif canonical_tool_type == "ball_mill":
        method_names = (
            "CreateMillToolBuilder",
            "CreateBallMillToolBuilder",
        )
    else:
        method_names = (
            "CreateMillToolBuilder",
        )
    last_exc = None
    for method_name in method_names:
        factory = getattr(groups, method_name, None)
        if callable(factory):
            try:
                builder = factory(tool)
                if builder is not None:
                    return builder, method_name
            except Exception as exc:
                last_exc = exc
    if last_exc is not None:
        raise last_exc
    raise RuntimeError(
        "NX CAMGroupCollection does not expose a compatible tool builder for %s"
        % canonical_tool_type
    )


def _set_optional_builder_scalar(builder, attr_names, value):
    for attr_name in attr_names:
        target = getattr(builder, attr_name, None)
        if target is None:
            continue
        if hasattr(target, "InheritanceStatus"):
            target.InheritanceStatus = False
        if hasattr(target, "Value"):
            target.Value = value
            return attr_name
        try:
            setattr(builder, attr_name, value)
            return attr_name
        except Exception:
            continue
    return None


def op_create_cam_cutting_tool(ops, params):
    cam = ops._cam_module()
    session = ops.NXOpen.Session.GetSession()
    setup = ops._cam_setup()

    canonical_type = normalize_tool_type(params.get("tool_type", "end_mill"))
    default_names = {
        "end_mill": "T01_END_MILL",
        "ball_mill": "T02_BALL_MILL",
        "bull_nose": "T03_BULL_NOSE",
        "face_mill": "T04_FACE_MILL",
        "chamfer_mill": "T05_CHAMFER_MILL",
        "drill": "T06_DRILL",
        "spot_drill": "T07_SPOT_DRILL",
    }
    name = ops._cam_safe_name("name", params.get("name", default_names[canonical_type]))
    diameter = _positive_number("diameter", params.get("diameter", 10.0))
    flute_length = _positive_number(
        "flute_length", params.get("flute_length", diameter * 3.0)
    )
    overall_length = _positive_number(
        "overall_length",
        params.get("overall_length", max(60.0, flute_length * 2.0)),
    )
    if flute_length > overall_length:
        raise ValueError("flute_length must not exceed overall_length")

    default_flutes = 2 if canonical_type in ("drill", "spot_drill", "ball_mill") else 4
    flute_count = int(params.get("flute_count", default_flutes))
    tool_number = int(params.get("tool_number", 1))
    if not 1 <= flute_count <= 24:
        raise ValueError("flute_count must be between 1 and 24")
    if not 1 <= tool_number <= 9999:
        raise ValueError("tool_number must be between 1 and 9999")

    raw_corner = params.get("corner_radius")
    if canonical_type == "ball_mill":
        half_dia = diameter * 0.5
        if raw_corner is not None and float(raw_corner) != 0.0:
            given = _positive_number("corner_radius", raw_corner)
            if abs(given - half_dia) > 1.0e-4:
                raise ValueError(
                    "ball_mill corner_radius must equal diameter / 2 (%.4f)" % half_dia
                )
        corner_radius = half_dia
    elif canonical_type == "bull_nose":
        if raw_corner is None:
            corner_radius = round(min(1.0, diameter * 0.1), 4)
        else:
            corner_radius = _positive_number("corner_radius", raw_corner)
        if corner_radius >= diameter * 0.5:
            raise ValueError(
                "bull_nose corner_radius must be strictly less than diameter / 2"
            )
    else:
        corner_radius = (
            _non_negative_number("corner_radius", raw_corner)
            if raw_corner is not None
            else 0.0
        )
        if corner_radius > diameter * 0.5:
            raise ValueError("corner_radius must not exceed diameter / 2")

    default_tip = 90.0 if canonical_type == "spot_drill" else 118.0
    tip_angle_deg = None
    if canonical_type in ("drill", "spot_drill", "chamfer_mill"):
        raw_tip = params.get("tip_angle_deg", default_tip)
        tip_angle_deg = _positive_number("tip_angle_deg", raw_tip)
        if not 10.0 <= tip_angle_deg < 180.0:
            raise ValueError("tip_angle_deg must be between 10 and 180 degrees")

    shank_diameter = params.get("shank_diameter")
    if shank_diameter is not None:
        shank_diameter = _positive_number("shank_diameter", shank_diameter)
    holder_sections = ops._normalize_cam_tool_sections(
        "holder_sections", params.get("holder_sections")
    )
    shank_sections = ops._normalize_cam_tool_sections(
        "shank_sections", params.get("shank_sections")
    )

    template_type, template_subtype = _resolve_tool_template(
        session, cam, canonical_type
    )
    try:
        tool = setup.CAMGroupCollection.FindObject(name)
        created = False
    except Exception:
        root = setup.GetRoot(cam.CAMSetup.View.MachineTool)
        tool = setup.CAMGroupCollection.CreateTool(
            root,
            template_type,
            template_subtype,
            cam.NCGroupCollection.UseDefaultName.FalseValue,
            name,
        )
        created = True

    builder, builder_factory = _create_tool_builder_for_type(
        setup, tool, canonical_type
    )
    applied_fields = {}
    try:
        for field_key, candidates, val in (
            ("diameter", ("TlDiameterBuilder",), diameter),
            ("flute_length", ("TlFluteLnBuilder",), flute_length),
            ("overall_length", ("TlHeightBuilder",), overall_length),
            ("flute_count", ("TlNumFlutesBuilder",), flute_count),
            ("tool_number", ("TlNumberBuilder",), tool_number),
            (
                "length_offset_register",
                ("TlAdjRegBuilder",),
                int(params.get("length_offset_register", tool_number)),
            ),
        ):
            matched = _set_optional_builder_scalar(builder, candidates, val)
            if matched:
                applied_fields[field_key] = matched

        if corner_radius > 0.0:
            matched_corner = _set_optional_builder_scalar(
                builder,
                ("TlCor1RadBuilder", "TlCornerRadiusBuilder"),
                corner_radius,
            )
            if matched_corner:
                applied_fields["corner_radius"] = matched_corner

        if tip_angle_deg is not None:
            matched_tip = _set_optional_builder_scalar(
                builder,
                ("TlPointAngBuilder", "TlTipAngBuilder", "TlIncludedAngBuilder"),
                tip_angle_deg,
            )
            if matched_tip:
                applied_fields["tip_angle_deg"] = matched_tip

        if shank_diameter is not None:
            matched_shank = _set_optional_builder_scalar(
                builder, ("TlShankDiaBuilder",), shank_diameter
            )
            if matched_shank:
                applied_fields["shank_diameter"] = matched_shank

        if holder_sections is not None and hasattr(builder, "HolderSectionBuilder"):
            ops._replace_cam_tool_sections(
                builder.HolderSectionBuilder, holder_sections
            )
        if shank_sections is not None and hasattr(builder, "ShankSectionBuilder"):
            ops._replace_cam_tool_sections(
                builder.ShankSectionBuilder, shank_sections
            )
        builder.Commit()
    finally:
        builder.Destroy()

    tool_profile = ops._cam_tool_profile_record(setup, tool)
    setup.SetTemplateStatus([tool], False, False)
    return {
        "ok": True,
        "created": created,
        "name": name,
        "tool_type": canonical_type,
        "resolved_template_type": template_type,
        "resolved_template_subtype": template_subtype,
        "builder_factory": builder_factory,
        "applied_fields": applied_fields,
        "diameter": diameter,
        "flute_length": flute_length,
        "overall_length": overall_length,
        "flute_count": flute_count,
        "tool_number": tool_number,
        "corner_radius": corner_radius,
        "tip_angle_deg": tip_angle_deg,
        "shank_diameter": tool_profile.get("shank_diameter", shank_diameter),
        "holder_sections": tool_profile.get("holder_sections", []),
        "shank_sections": tool_profile.get("shank_sections", []),
        "simulation_geometry": {
            "cutter_ready": tool_profile.get("cutter_geometry_ready", True),
            "shank_ready": tool_profile.get("shank_geometry_ready", False),
            "holder_ready": tool_profile.get("holder_geometry_ready", False),
        },
        "template_status": ops._cam_template_status(setup, tool),
        "cam_object": ops._cam_object_record(setup, tool),
    }


def configure_extended_cam_parameters(ops, cam, builder, params):
    """Apply stepover, cut levels, cut pattern, stock allowance, and engage feed on a CAM builder."""
    stepover_mm = params.get("stepover_mm")
    stepover_percent = params.get("stepover_percent")
    if stepover_mm is not None and stepover_percent is not None:
        raise ValueError("specify either stepover_mm or stepover_percent, not both")

    applied = {}

    # 1. Cut levels & depth per cut / peck depth
    depth_per_cut = params.get("depth_per_cut")
    if depth_per_cut is not None:
        dpc = _positive_number("depth_per_cut", depth_per_cut)
        if hasattr(builder, "DepthPerCut"):
            ops._cam_set_builder_real(builder, "DepthPerCut", dpc)
            applied["depth_per_cut"] = dpc
        elif hasattr(builder, "CutLevel") and hasattr(
            builder.CutLevel, "GlobalDepthPerCut"
        ):
            target = builder.CutLevel.GlobalDepthPerCut
            if hasattr(target, "InheritanceStatus"):
                target.InheritanceStatus = False
            target.Value = dpc
            applied["depth_per_cut"] = dpc
        elif hasattr(builder, "CutParameters"):
            matched = _set_optional_builder_scalar(
                builder.CutParameters,
                ("MaxCutDepth", "DepthPerCut", "Stepover"),
                dpc,
            )
            if matched:
                applied["depth_per_cut"] = dpc

    peck_depth = params.get("peck_depth")
    if peck_depth is not None:
        peck_val = _positive_number("peck_depth", peck_depth)
        for owner in (
            builder,
            getattr(builder, "CutParameters", None),
            getattr(builder, "CycleTable", None),
        ):
            if owner is None:
                continue
            matched = _set_optional_builder_scalar(
                owner,
                ("Stepover", "AxialStepover", "PeckIncrement", "DepthPerCut"),
                peck_val,
            )
            if matched:
                applied["peck_depth"] = peck_val
                break

    total_depth = params.get("total_depth")
    if total_depth is not None:
        td_val = _positive_number("total_depth", total_depth)
        for owner in (builder, getattr(builder, "CutLevel", None)):
            if owner is None:
                continue
            matched = _set_optional_builder_scalar(
                owner,
                ("Depth", "TotalDepth", "HoleDepth", "RangeDepth"),
                td_val,
            )
            if matched:
                applied["total_depth"] = td_val
                break

    # 2. Stepover (constant mm or % of tool diameter/flat)
    stepover_owners = [
        getattr(builder, "BndStepover", None),
        getattr(
            getattr(builder, "DmareaMillingBuilder", None),
            "AmStepoverBuilder",
            None,
        ),
        getattr(getattr(builder, "CutParameters", None), "Stepover", None),
    ]
    stepover_builder = next((item for item in stepover_owners if item is not None), None)
    if stepover_mm is not None:
        mm_val = _positive_number("stepover_mm", stepover_mm)
        if stepover_builder is not None:
            stepover_types = getattr(
                getattr(cam, "StepoverBuilder", None), "StepoverTypes", None
            )
            if stepover_types is not None and hasattr(stepover_types, "Constant"):
                try:
                    stepover_builder.StepoverType = stepover_types.Constant
                except Exception:
                    pass
            matched = _set_optional_builder_scalar(
                stepover_builder,
                ("DistanceBuilder", "Distance", "Value"),
                mm_val,
            )
            if matched:
                applied["stepover_mm"] = mm_val
    elif stepover_percent is not None:
        pct_val = _positive_number("stepover_percent", stepover_percent)
        if pct_val > 100.0:
            raise ValueError("stepover_percent must be <= 100")
        if stepover_builder is not None:
            stepover_types = getattr(
                getattr(cam, "StepoverBuilder", None), "StepoverTypes", None
            )
            if stepover_types is not None:
                for enum_attr in ("PercentToolFlat", "PercentToolDiameter", "Percent"):
                    if hasattr(stepover_types, enum_attr):
                        try:
                            stepover_builder.StepoverType = getattr(
                                stepover_types, enum_attr
                            )
                            break
                        except Exception:
                            pass
            matched = _set_optional_builder_scalar(
                stepover_builder,
                ("PercentToolFlatBuilder", "PercentBuilder", "Percent"),
                pct_val,
            )
            if matched:
                applied["stepover_percent"] = pct_val

    # 3. Cut pattern
    cut_pattern = params.get("cut_pattern")
    if cut_pattern is not None:
        pattern_token = (
            str(cut_pattern).strip().lower().replace("-", "_").replace(" ", "_")
        )
        enum_map = {
            "follow_part": ("FollowPart",),
            "follow_periphery": ("FollowPeriphery",),
            "zig": ("Zig",),
            "zig_zag": ("ZigZag",),
            "profile": ("Profile",),
            "concentric": ("Concentric", "FollowPeriphery"),
        }
        if pattern_token not in enum_map:
            raise ValueError(
                "cut_pattern must be one of: follow_part, follow_periphery, zig, zig_zag, profile, concentric"
            )
        pattern_owners = [
            getattr(builder, "CutPatternBuilder", None),
            getattr(
                getattr(builder, "DmareaMillingBuilder", None),
                "AmCutPatternBuilder",
                None,
            ),
        ]
        pattern_enum_cls = getattr(
            getattr(cam, "CutPatternBuilder", None), "Types", None
        )
        for p_owner in pattern_owners:
            if p_owner is None:
                continue
            if pattern_enum_cls is not None:
                for enum_name in enum_map[pattern_token]:
                    if hasattr(pattern_enum_cls, enum_name):
                        try:
                            p_owner.CutPattern = getattr(pattern_enum_cls, enum_name)
                            applied["cut_pattern"] = pattern_token
                            break
                        except Exception:
                            pass
            elif hasattr(p_owner, "CutPattern"):
                p_owner.CutPattern = pattern_token
                applied["cut_pattern"] = pattern_token
            if "cut_pattern" in applied:
                break

    # 4. Stock allowance (part_stock & floor_stock)
    cut_params = getattr(builder, "CutParameters", None)
    part_stock = params.get("part_stock")
    if part_stock is not None:
        ps_val = _non_negative_number("part_stock", part_stock)
        if cut_params is not None:
            matched = _set_optional_builder_scalar(
                cut_params, ("PartStock", "Intol"), ps_val
            )
            if matched == "PartStock":
                applied["part_stock"] = ps_val
    floor_stock = params.get("floor_stock")
    if floor_stock is not None:
        fs_val = _non_negative_number("floor_stock", floor_stock)
        if cut_params is not None:
            if hasattr(cut_params, "FloorSameAsPartStock"):
                try:
                    cut_params.FloorSameAsPartStock = False
                except Exception:
                    pass
            matched = _set_optional_builder_scalar(
                cut_params, ("FloorStock", "PartFloorStock"), fs_val
            )
            if matched:
                applied["floor_stock"] = fs_val

    # 5. Optional engage feed on FeedsBuilder
    engage_feed = params.get("engage_feed")
    if engage_feed is not None and hasattr(builder, "FeedsBuilder"):
        ef_val = _positive_number("engage_feed", engage_feed)
        feed_unit = getattr(getattr(cam, "FeedRateUnit", None), "PerMinute", None)
        if hasattr(builder.FeedsBuilder, "FeedEngageBuilder"):
            ops._cam_set_inheritable_value(
                builder.FeedsBuilder, "FeedEngageBuilder", ef_val, feed_unit
            )
            applied["engage_feed"] = ef_val

    return applied


def _auto_detect_cylindrical_hole_faces(ops, work, params, target_diameter=None):
    resolved_body = ops._body_from_topology_params(work, params)
    body = resolved_body[0] if isinstance(resolved_body, tuple) else resolved_body
    face_objects = list(body.GetFaces())
    faces, _edges = ops._topology_records(body)
    matched_faces = []
    matched_records = []
    for rec in faces:
        uf_type = int(rec.get("uf_type", 0))
        radius = float(rec.get("radius", 0.0) or 0.0)
        # In NXOpen.UF, UF_MODL_CYLINDRICAL_FACE == 16 (and cylindrical faces report radius > 0)
        if uf_type != 16 and radius <= 1.0e-6:
            continue
        if radius > 1.0e-6 and target_diameter is not None:
            actual_dia = radius * 2.0
            if abs(actual_dia - float(target_diameter)) > max(0.25, float(target_diameter) * 0.05):
                continue
        idx = rec.get("index")
        if idx is not None and 0 <= int(idx) < len(face_objects):
            matched_faces.append(face_objects[int(idx)])
            matched_records.append(rec)
    return matched_faces, matched_records


def _assign_drilling_hole_geometry(ops, builder, hole_faces):
    if not hole_faces:
        return None
    # Try NX HoleMaking FeatureGeometry API first, then standard geometry properties
    if hasattr(builder, "GetFeatureGeometry"):
        try:
            feat_geom = builder.GetFeatureGeometry()
            if feat_geom is not None:
                if hasattr(feat_geom, "AddFeatures"):
                    feat_geom.AddFeatures(hole_faces)
                    return {"target": "FeatureGeometry.AddFeatures", "objects_added": len(hole_faces)}
                if hasattr(feat_geom, "GeometryList"):
                    gset = feat_geom.CreateGeometrySet()
                    gset.Selection.Add(hole_faces)
                    feat_geom.GeometryList.Append(gset)
                    return {"target": "FeatureGeometry.GeometryList", "objects_added": len(hole_faces)}
        except Exception:
            pass
    for prop in ("HoleGeometry", "FeatureGeometry", "CutAreaGeometry", "PartGeometry"):
        if hasattr(builder, prop):
            res = ops._cam_append_geometry(builder, prop, hole_faces)
            if res is not None:
                res["target"] = prop
                return res
    return {"target": "unassigned", "objects_added": 0}


def op_create_cam_standard_operation(ops, params):
    cam = ops._cam_module()
    session = ops.NXOpen.Session.GetSession()
    setup = ops._cam_setup()
    work = ops._work_part()

    canonical_op = normalize_operation_type(params.get("operation_type"))
    effective_op = (
        "peck_drilling"
        if canonical_op == "drilling" and params.get("peck_depth") is not None
        else canonical_op
    )
    name = ops._cam_safe_name("name", params.get("name", "MCP_%s" % canonical_op.upper()))
    tool_name = ops._cam_safe_name("tool_name", params.get("tool_name", "T01_END_MILL"))

    # Pre-validate cutting parameters before mutating the NX CAM tree
    if params.get("stepover_mm") is not None and params.get("stepover_percent") is not None:
        raise ValueError("specify either stepover_mm or stepover_percent, not both")
    if params.get("stepover_percent") is not None:
        pct = _positive_number("stepover_percent", params.get("stepover_percent"))
        if pct > 100.0:
            raise ValueError("stepover_percent must be <= 100")
    if params.get("stepover_mm") is not None:
        _positive_number("stepover_mm", params.get("stepover_mm"))

    template_type, template_subtype = _resolve_operation_template(
        session, cam, effective_op
    )
    created_res = ops._op_create_cam_operation(
        {
            "name": name,
            "template_type": template_type,
            "template_subtype": template_subtype,
            "program_name": params.get("program_name", "MCP_PROGRAM"),
            "method_name": params.get("method_name", "MCP_METHOD"),
            "tool_name": tool_name,
            "geometry_name": params.get("geometry_name", "MCP_WORKPIECE"),
            "allow_template_parents": bool(params.get("allow_template_parents", False)),
        }
    )

    operation = ops._cam_find_operation(setup, name)
    builder = setup.CAMOperationCollection.CreateBuilder(operation)
    assignments = {}
    extended_params = {}
    feeds = {}
    detected_holes = []
    try:
        body_indices = params.get("part_body_indices")
        if body_indices is not None:
            if not isinstance(body_indices, list) or not body_indices:
                raise ValueError("part_body_indices must be a non-empty list")
            all_bodies = list(work.Bodies)
            part_bodies = []
            for raw_index in body_indices:
                idx = int(raw_index)
                if idx < 0 or idx >= len(all_bodies):
                    raise ValueError("part body index is out of range: %s" % idx)
                part_bodies.append(all_bodies[idx])
            if hasattr(builder, "PartGeometry"):
                assignments["part_geometry"] = ops._cam_append_geometry(
                    builder, "PartGeometry", part_bodies
                )

        for result_name, prop_name, param_key in (
            ("cut_area", "CutAreaGeometry", "cut_area_face_selectors"),
            ("wall", "WallGeometry", "wall_face_selectors"),
            ("check", "CheckGeometry", "check_face_selectors"),
        ):
            faces = ops._cam_face_objects(work, params, params.get(param_key))
            if faces and hasattr(builder, prop_name):
                assignments[result_name] = ops._cam_append_geometry(
                    builder, prop_name, faces
                )

        if canonical_op in ("drilling", "peck_drilling"):
            hole_faces = ops._cam_face_objects(
                work, params, params.get("hole_face_selectors")
            )
            if not hole_faces and bool(params.get("auto_detect_holes", False)):
                target_dia = params.get("hole_diameter")
                if target_dia is not None:
                    target_dia = _positive_number("hole_diameter", target_dia)
                hole_faces, detected_holes = _auto_detect_cylindrical_hole_faces(
                    ops, work, params, target_dia
                )
            if hole_faces:
                assignments["holes"] = _assign_drilling_hole_geometry(
                    ops, builder, hole_faces
                )

        for scalar_key, builder_prop in (
            ("top_offset", "TopOffset"),
            ("safe_clearance", "SafeClearance"),
        ):
            val = params.get(scalar_key)
            if val is not None and hasattr(builder, builder_prop):
                extended_params[scalar_key] = ops._cam_set_builder_real(
                    builder, builder_prop, val
                )

        extended_params.update(
            configure_extended_cam_parameters(ops, cam, builder, params)
        )
        feeds = ops._cam_configure_feeds(cam, builder, params)
        validation = bool(builder.Validate())
        builder.Commit()
    finally:
        builder.Destroy()

    generation_report = None
    if bool(params.get("generate_toolpath", False)):
        generation_report = ops._op_generate_cam_toolpath(
            {
                "operation_names": [name],
                "backend": str(params.get("backend", "auto")),
            }
        )

    op_record = ops._cam_object_record(setup, operation)
    return {
        "ok": validation and (
            generation_report is None or bool(generation_report.get("ok"))
        ),
        "name": name,
        "operation_type": canonical_op,
        "resolved_template_type": template_type,
        "resolved_template_subtype": template_subtype,
        "parents": created_res["parents"],
        "builder_type": created_res.get("builder_type") or type(operation).__name__,
        "validation_passed": validation,
        "assignments": assignments,
        "detected_hole_count": len(detected_holes),
        "parameters": extended_params,
        "feeds": feeds,
        "toolpath_generated": bool(op_record.get("path_exists")),
        "generation_report": generation_report,
        "operation": op_record,
    }


def _candidate_template_post_files():
    candidates = []
    cam_post_dir = os.environ.get("UGII_CAM_POST_DIR", "").strip()
    if cam_post_dir:
        candidates.append(os.path.join(cam_post_dir, "template_post.dat"))
    ugii_base = os.environ.get("UGII_BASE_DIR", "").strip()
    if ugii_base:
        candidates.append(
            os.path.join(
                ugii_base, "MACH", "resource", "postprocessor", "template_post.dat"
            )
        )
    return candidates


def parse_template_post_dat(text, base_dir=None):
    """Parse NX template_post.dat entries without exposing private filesystem paths."""
    posts = []
    seen = set()
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("!"):
            continue
        parts = [part.strip() for part in line.split(",")]
        if not parts or not parts[0]:
            continue
        machine_type = parts[0]
        if not re.match(r"^[A-Za-z0-9_.\-+ ]+$", machine_type):
            continue
        key = machine_type.lower()
        if key in seen:
            continue
        seen.add(key)
        tcl_token = parts[1] if len(parts) > 1 else ""
        def_token = parts[2] if len(parts) > 2 else ""
        tcl_exists = None
        def_exists = None
        if base_dir and tcl_token:
            expanded_tcl = os.path.expandvars(tcl_token)
            if not os.path.isabs(expanded_tcl):
                expanded_tcl = os.path.join(base_dir, expanded_tcl)
            tcl_exists = os.path.isfile(expanded_tcl)
        if base_dir and def_token:
            expanded_def = os.path.expandvars(def_token)
            if not os.path.isabs(expanded_def):
                expanded_def = os.path.join(base_dir, expanded_def)
            def_exists = os.path.isfile(expanded_def)
        posts.append(
            {
                "machine_type": machine_type,
                "has_tcl_reference": bool(tcl_token),
                "has_def_reference": bool(def_token),
                "tcl_exists": tcl_exists,
                "def_exists": def_exists,
            }
        )
    return posts


def op_list_cam_postprocessors(ops, _params):
    registry_found = False
    posts = []
    for candidate in _candidate_template_post_files():
        if os.path.isfile(candidate):
            registry_found = True
            with open(candidate, "r", encoding="utf-8", errors="replace") as handle:
                posts = parse_template_post_dat(
                    handle.read(), os.path.dirname(candidate)
                )
            break
    postprocess_enabled = os.environ.get(
        "NX_MCP_ENABLE_POSTPROCESS", "0"
    ).strip().lower() in ("1", "true", "yes", "on")
    return {
        "ok": True,
        "registry_found": registry_found,
        "postprocessor_count": len(posts),
        "postprocessors": posts,
        "postprocess_enabled": postprocess_enabled,
        "required_confirmation": ops._CAM_POST_CONFIRMATION,
    }


_GCODE_WORD_PATTERN = re.compile(r"\b([GMTFSXYZABC])([+-]?\d+(?:\.\d+)?)\b", re.IGNORECASE)


def summarize_nc_gcode_text(text, max_preview_lines=8):
    lines = (text or "").splitlines()
    non_empty = [line.strip() for line in lines if line.strip()]
    g_codes = set()
    m_codes = set()
    tools = set()
    max_spindle = None
    max_feed = None
    rapid_moves = 0
    linear_or_arc_moves = 0
    bounds = {}

    for line in non_empty:
        if line.startswith("(") or line.startswith(";"):
            continue
        code_part = line.split(";")[0]
        for letter_raw, number_raw in _GCODE_WORD_PATTERN.findall(code_part):
            letter = letter_raw.upper()
            try:
                val = float(number_raw)
            except ValueError:
                continue
            if letter == "G":
                formatted = (
                    "G%02d" % int(val)
                    if abs(val - int(val)) < 1e-6 and 0 <= int(val) < 10
                    else ("G%d" % int(val) if abs(val - int(val)) < 1e-6 else "G%s" % number_raw)
                )
                g_codes.add(formatted)
                if formatted in ("G00", "G0"):
                    rapid_moves += 1
                elif formatted in ("G01", "G02", "G03"):
                    linear_or_arc_moves += 1
            elif letter == "M":
                formatted = (
                    "M%02d" % int(val)
                    if abs(val - int(val)) < 1e-6 and 0 <= int(val) < 10
                    else "M%d" % int(val)
                )
                m_codes.add(formatted)
            elif letter == "T":
                tools.add("T%d" % int(val))
            elif letter == "S":
                max_spindle = val if max_spindle is None else max(max_spindle, val)
            elif letter == "F":
                max_feed = val if max_feed is None else max(max_feed, val)
            elif letter in ("X", "Y", "Z", "A", "B", "C"):
                entry = bounds.get(letter)
                if entry is None:
                    bounds[letter] = [val, val]
                else:
                    entry[0] = min(entry[0], val)
                    entry[1] = max(entry[1], val)

    has_program_end = any(code in m_codes for code in ("M30", "M02")) or any(
        "M30" in ln.upper() or "M02" in ln.upper() or "END PGM" in ln.upper()
        for ln in non_empty[-10:]
    )
    return {
        "total_lines": len(lines),
        "non_empty_lines": len(non_empty),
        "g_codes": sorted(g_codes),
        "m_codes": sorted(m_codes),
        "tools": sorted(tools),
        "max_spindle_rpm": max_spindle,
        "max_feed_rate": max_feed,
        "rapid_move_words": rapid_moves,
        "cutting_move_words": linear_or_arc_moves,
        "axis_bounds": {axis: {"min": rng[0], "max": rng[1]} for axis, rng in sorted(bounds.items())},
        "has_program_end": has_program_end,
        "header_preview": non_empty[:max_preview_lines],
        "footer_preview": non_empty[-max_preview_lines:] if len(non_empty) > max_preview_lines else non_empty,
    }


def op_inspect_cam_nc_output(ops, params):
    path = ops._workspace_exchange_path(
        params.get("file_name"),
        {".nc", ".tap", ".mpf", ".ptp", ".h"},
        must_exist=True,
    )
    max_preview_lines = int(params.get("max_preview_lines", 8))
    if not 1 <= max_preview_lines <= 50:
        raise ValueError("max_preview_lines must be between 1 and 50")
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        content = handle.read()
    summary = summarize_nc_gcode_text(content, max_preview_lines=max_preview_lines)
    return {
        "ok": True,
        "file_path": path,
        "file_name": os.path.basename(path),
        "file_size": os.path.getsize(path),
        "summary": summary,
        "production_certified": False,
    }
