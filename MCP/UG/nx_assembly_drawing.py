# -*- coding: utf-8 -*-
"""Complex Assembly Engineering Drawing workflows for Siemens NX (NXOpen / UF)."""

from __future__ import print_function

import math
import os


_SHEET_SIZES_MM = (
    ("A4", 297.0, 210.0),
    ("A3", 420.0, 297.0),
    ("A2", 594.0, 420.0),
    ("A1", 841.0, 594.0),
    ("A0", 1189.0, 841.0),
)

# Standard ISO 5455 / GB/T 14690 scales: (ratio, numerator, denominator)
_STANDARD_SCALES = (
    (5.0, 5.0, 1.0),
    (2.5, 5.0, 2.0),
    (2.0, 2.0, 1.0),
    (1.0, 1.0, 1.0),
    (0.5, 1.0, 2.0),
    (0.4, 2.0, 5.0),
    (0.25, 1.0, 4.0),
    (0.2, 1.0, 5.0),
    (0.1, 1.0, 10.0),
    (0.05, 1.0, 20.0),
    (0.04, 1.0, 25.0),
    (0.02, 1.0, 50.0),
    (0.01, 1.0, 100.0),
)

# Standard NX model view projection axes: (u_axis_horizontal, v_axis_vertical)
_VIEW_AXES = {
    "front": ([1.0, 0.0, 0.0], [0.0, 0.0, 1.0]),
    "top": ([1.0, 0.0, 0.0], [0.0, 1.0, 0.0]),
    "right": ([0.0, 1.0, 0.0], [0.0, 0.0, 1.0]),
    "left": ([0.0, -1.0, 0.0], [0.0, 0.0, 1.0]),
    "back": ([-1.0, 0.0, 0.0], [0.0, 0.0, 1.0]),
    "bottom": ([1.0, 0.0, 0.0], [0.0, -1.0, 0.0]),
    "isometric": (
        [0.70710678, 0.70710678, 0.0],
        [-0.40824829, 0.40824829, 0.81649658],
    ),
    "trimetric": (
        [0.8660254, 0.5, 0.0],
        [-0.25, 0.4330127, 0.8660254],
    ),
}

# In-process BOM & view metadata registry keyed by (part_leaf, sheet_name)
_DRAWING_STATE_CACHE = {}


def _state_key(work, sheet):
    part_name = str(getattr(work, "Leaf", None) or "WORK_PART")
    sheet_name = str(getattr(sheet, "Name", None) or "SHEET")
    return (part_name, sheet_name)


def _sheet_state(work, sheet):
    key = _state_key(work, sheet)
    state = _DRAWING_STATE_CACHE.get(key)
    if state is None:
        state = {
            "bom_items": [],
            "parts_list_bounds": None,
            "title_block_bounds": None,
            "view_records": {},
            "balloons": [],
        }
        _DRAWING_STATE_CACHE[key] = state
    return state


def _dot3(a, b):
    return float(a[0]) * float(b[0]) + float(a[1]) * float(b[1]) + float(a[2]) * float(b[2])


def _transform_point(origin, orientation, local_pt):
    lx, ly, lz = float(local_pt[0]), float(local_pt[1]), float(local_pt[2])
    if orientation is None:
        return [float(origin[0]) + lx, float(origin[1]) + ly, float(origin[2]) + lz]
    return [
        float(origin[0]) + lx * float(orientation.Xx) + ly * float(orientation.Yx) + lz * float(orientation.Zx),
        float(origin[1]) + lx * float(orientation.Xy) + ly * float(orientation.Yy) + lz * float(orientation.Zy),
        float(origin[2]) + lx * float(orientation.Xz) + ly * float(orientation.Yz) + lz * float(orientation.Zz),
    ]


def _transform_direction(orientation, local_dir):
    if orientation is None:
        return [float(local_dir[0]), float(local_dir[1]), float(local_dir[2])]
    dx, dy, dz = float(local_dir[0]), float(local_dir[1]), float(local_dir[2])
    vec = [
        dx * float(orientation.Xx) + dy * float(orientation.Yx) + dz * float(orientation.Zx),
        dx * float(orientation.Xy) + dy * float(orientation.Yy) + dz * float(orientation.Zy),
        dx * float(orientation.Xz) + dy * float(orientation.Yz) + dz * float(orientation.Zz),
    ]
    norm = math.sqrt(sum(v * v for v in vec))
    if norm <= 1.0e-12:
        return [0.0, 0.0, 0.0]
    return [v / norm for v in vec]


def _merge_bbox(bbox, pt):
    if bbox is None:
        return {"min": [pt[0], pt[1], pt[2]], "max": [pt[0], pt[1], pt[2]]}
    return {
        "min": [min(bbox["min"][i], pt[i]) for i in range(3)],
        "max": [max(bbox["max"][i], pt[i]) for i in range(3)],
    }


def _finalize_bbox(bbox):
    if bbox is None:
        bbox = {"min": [-50.0, -50.0, -50.0], "max": [50.0, 50.0, 50.0]}
    spans = [max(1.0, float(bbox["max"][i] - bbox["min"][i])) for i in range(3)]
    center = [(bbox["min"][i] + bbox["max"][i]) * 0.5 for i in range(3)]
    return {
        "min": [round(float(v), 4) for v in bbox["min"]],
        "max": [round(float(v), 4) for v in bbox["max"]],
        "size": [round(v, 4) for v in spans],
        "center": [round(v, 4) for v in center],
    }


def _read_string_attribute(obj, keys, default=""):
    for key in keys:
        for getter_name in ("GetUserAttributeAsString", "GetStringUserAttribute"):
            getter = getattr(obj, getter_name, None)
            if callable(getter):
                try:
                    if getter_name == "GetUserAttributeAsString":
                        attr_type = getattr(
                            getattr(obj, "AttributeType", None), "String", None
                        )
                        if attr_type is not None:
                            val = getter(key, attr_type, -1)
                        else:
                            val = getter(key, -1)
                    else:
                        val = getter(key, -1)
                    if val and str(val).strip():
                        return str(val).strip()
                except Exception:
                    continue
        attrs = getattr(obj, "Attributes", None)
        if isinstance(attrs, dict) and attrs.get(key):
            return str(attrs[key]).strip()
    return default


def _leaf_or_top_components(work, scope="top_level"):
    comp_asm = getattr(work, "ComponentAssembly", None)
    root = getattr(comp_asm, "RootComponent", None) if comp_asm is not None else None
    if root is None or getattr(root, "Tag", 0) == 0:
        return []
    top_children = list(root.GetChildren())
    if scope == "top_level":
        return top_children

    leaves = []
    seen = set()

    def visit(comp):
        tag = int(getattr(comp, "Tag", id(comp)))
        if tag in seen:
            return
        seen.add(tag)
        children = list(comp.GetChildren())
        if not children:
            leaves.append(comp)
        else:
            for child in children:
                visit(child)

    for child in top_children:
        visit(child)
    return leaves


def _all_leaf_components(work):
    return _leaf_or_top_components(work, scope="leaves_only")


def _extract_body_edges_world(component, body, origin, orientation):
    records = []
    get_edges = getattr(body, "GetEdges", None)
    if not callable(get_edges):
        return records
    for idx, proto_edge in enumerate(get_edges()):
        start, end = proto_edge.GetVertices()
        p0 = _transform_point(
            origin, orientation, [float(start.X), float(start.Y), float(start.Z)]
        )
        p1 = _transform_point(
            origin, orientation, [float(end.X), float(end.Y), float(end.Z)]
        )
        mid = [(p0[i] + p1[i]) * 0.5 for i in range(3)]
        delta = [p1[i] - p0[i] for i in range(3)]
        length = math.sqrt(sum(d * d for d in delta))
        direction = [d / length for d in delta] if length > 1.0e-9 else [0.0, 0.0, 0.0]
        occ_edge = None
        if component is not None and hasattr(component, "FindOccurrence"):
            try:
                occ_edge = component.FindOccurrence(proto_edge)
            except Exception:
                occ_edge = None
        records.append(
            {
                "object": occ_edge if occ_edge is not None else proto_edge,
                "proto_edge": proto_edge,
                "component": component,
                "component_name": getattr(component, "Name", None) if component is not None else None,
                "index": idx,
                "tag": int(getattr(occ_edge if occ_edge is not None else proto_edge, "Tag", idx + 1)),
                "start": p0,
                "end": p1,
                "midpoint": mid,
                "direction": direction,
                "length": length,
            }
        )
    return records


def collect_assembly_drawing_geometry(ops, work, explosion=None):
    """Collect world-space bounding boxes and occurrence edges across an assembly or single part."""
    exploded_map = ops._exploded_component_map(explosion) if explosion is not None else {}
    leaves = _all_leaf_components(work)
    overall_bbox = None
    edge_records = []
    component_summaries = []

    if leaves:
        for comp in leaves:
            comp_tag = int(getattr(comp, "Tag", 0))
            if comp_tag in exploded_map:
                pos_pt, orient = exploded_map[comp_tag].GetPosition()
            else:
                pos_pt, orient = comp.GetPosition()
            origin = [float(pos_pt.X), float(pos_pt.Y), float(pos_pt.Z)]
            comp_bbox = None
            proto = getattr(comp, "Prototype", None)
            bodies = list(getattr(proto, "Bodies", []) or [])
            comp_edges = []
            for body in bodies:
                body_edges = _extract_body_edges_world(comp, body, origin, orient)
                for edge_rec in body_edges:
                    comp_bbox = _merge_bbox(comp_bbox, edge_rec["start"])
                    comp_bbox = _merge_bbox(comp_bbox, edge_rec["end"])
                    overall_bbox = _merge_bbox(overall_bbox, edge_rec["start"])
                    overall_bbox = _merge_bbox(overall_bbox, edge_rec["end"])
                comp_edges.extend(body_edges)
                edge_records.extend(body_edges)
            if comp_bbox is None:
                # Fallback bounding envelope around component origin when prototype bodies are lightweight
                half = float(getattr(comp, "ApproxHalfExtent", 25.0))
                comp_bbox = {
                    "min": [origin[0] - half, origin[1] - half, origin[2] - half],
                    "max": [origin[0] + half, origin[1] + half, origin[2] + half],
                }
                overall_bbox = _merge_bbox(overall_bbox, comp_bbox["min"])
                overall_bbox = _merge_bbox(overall_bbox, comp_bbox["max"])
            final_comp_bbox = _finalize_bbox(comp_bbox)
            component_summaries.append(
                {
                    "component": comp,
                    "tag": comp_tag,
                    "name": getattr(comp, "Name", None),
                    "display_name": getattr(comp, "DisplayName", None) or getattr(comp, "Name", None),
                    "journal_id": getattr(comp, "JournalIdentifier", None),
                    "origin": origin,
                    "bbox": final_comp_bbox,
                    "centroid": final_comp_bbox["center"],
                    "edges": comp_edges,
                }
            )
    else:
        for body in list(getattr(work, "Bodies", []) or []):
            body_edges = _extract_body_edges_world(None, body, [0.0, 0.0, 0.0], None)
            for edge_rec in body_edges:
                overall_bbox = _merge_bbox(overall_bbox, edge_rec["start"])
                overall_bbox = _merge_bbox(overall_bbox, edge_rec["end"])
            edge_records.extend(body_edges)

    return {
        "is_assembly": bool(leaves),
        "bbox": _finalize_bbox(overall_bbox),
        "components": component_summaries,
        "edges": edge_records,
    }


def _view_axes_for_name(model_view_name, view_obj=None):
    matrix = getattr(view_obj, "Matrix", None) if view_obj is not None else None
    if matrix is not None and all(
        hasattr(matrix, attr) for attr in ("Xx", "Xy", "Xz", "Yx", "Yy", "Yz")
    ):
        u_axis = [float(matrix.Xx), float(matrix.Xy), float(matrix.Xz)]
        v_axis = [float(matrix.Yx), float(matrix.Yy), float(matrix.Yz)]
        if sum(x * x for x in u_axis) > 0.5 and sum(y * y for y in v_axis) > 0.5:
            return u_axis, v_axis
    token = str(model_view_name or "Front").strip().lower()
    return _VIEW_AXES.get(token, _VIEW_AXES["front"])


def _projected_span_mm(bbox_3d, model_view_name, scale_ratio):
    u_axis, v_axis = _VIEW_AXES.get(
        str(model_view_name or "front").strip().lower(), _VIEW_AXES["front"]
    )
    corners = []
    bmin, bmax = bbox_3d["min"], bbox_3d["max"]
    for x in (bmin[0], bmax[0]):
        for y in (bmin[1], bmax[1]):
            for z in (bmin[2], bmax[2]):
                pt = [x, y, z]
                corners.append((_dot3(pt, u_axis), _dot3(pt, v_axis)))
    us = [c[0] for c in corners]
    vs = [c[1] for c in corners]
    width = max(8.0, (max(us) - min(us)) * float(scale_ratio))
    height = max(8.0, (max(vs) - min(vs)) * float(scale_ratio))
    return width, height


def rectangles_overlap(rect_a, rect_b, clearance_mm=0.0):
    """Return True when two 2D [min_x, min_y, max_x, max_y] rectangles overlap within clearance_mm."""
    pad = float(clearance_mm)
    if rect_a[2] + pad <= rect_b[0] or rect_b[2] + pad <= rect_a[0]:
        return False
    if rect_a[3] + pad <= rect_b[1] or rect_b[3] + pad <= rect_a[1]:
        return False
    return True


def audit_sheet_collisions(named_boxes, clearance_mm=1.0):
    overlaps = []
    items = [(name, box) for name, box in named_boxes if box is not None]
    for i in range(len(items)):
        name_a, box_a = items[i]
        for j in range(i + 1, len(items)):
            name_b, box_b = items[j]
            if rectangles_overlap(box_a, box_b, clearance_mm=clearance_mm):
                overlaps.append(
                    {
                        "first": name_a,
                        "second": name_b,
                        "first_bounds": [round(float(v), 2) for v in box_a],
                        "second_bounds": [round(float(v), 2) for v in box_b],
                    }
                )
    return {
        "collision_free": len(overlaps) == 0,
        "overlap_count": len(overlaps),
        "overlaps": overlaps,
    }


def _nearest_standard_scale(target_ratio):
    ratio = float(target_ratio)
    for std_ratio, num, den in _STANDARD_SCALES:
        if std_ratio <= ratio + 1.0e-9:
            return std_ratio, num, den
    return _STANDARD_SCALES[-1]


def compute_assembly_drawing_layout(
    assembled_bbox,
    exploded_bbox=None,
    bom_row_count=4,
    requested_size="auto",
    requested_scale=None,
    projection="first",
    include_orthographic=True,
    include_isometric=True,
    include_exploded=True,
    include_section=False,
    include_detail=False,
    detail_radius_mm=15.0,
):
    """Select an ISO/GB metric sheet size, standard scale, and collision-free view coordinates."""
    projection_name = str(projection or "first").strip().lower()
    if projection_name not in ("first", "third"):
        raise ValueError("projection must be 'first' or 'third'")

    exp_bbox = exploded_bbox or assembled_bbox
    size_token = str(requested_size or "auto").strip().upper()
    has_col3 = bool(include_detail or (include_isometric and include_exploded))
    if size_token == "AUTO":
        if has_col3 and include_exploded:
            min_idx = 2  # A2+ when placing 6-7 views + BOM + Title Block
        elif include_exploded or bom_row_count >= 3 or include_section:
            min_idx = 1  # A3+
        else:
            min_idx = 0
        candidate_sheets = _SHEET_SIZES_MM[min_idx:]
    else:
        matched = [item for item in _SHEET_SIZES_MM if item[0] == size_token]
        if not matched:
            raise ValueError("size must be auto, A0, A1, A2, A3, or A4")
        candidate_sheets = tuple(matched)

    fw1, fh1 = _projected_span_mm(assembled_bbox, "Front", 1.0)
    tw1, th1 = _projected_span_mm(assembled_bbox, "Top", 1.0)
    sw1, sh1 = _projected_span_mm(assembled_bbox, "Right", 1.0)
    iw1, ih1 = _projected_span_mm(assembled_bbox, "Isometric", 1.0)
    ew1, eh1 = _projected_span_mm(exp_bbox, "Isometric", 1.0)
    det_diam = max(24.0, float(detail_radius_mm) * 4.0)

    chosen = None
    for sheet_size, sheet_w, sheet_h in candidate_sheets:
        left_margin = 20.0
        border = 10.0
        info_col_w = 135.0 if sheet_size == "A4" else 180.0
        title_h = 42.0 if sheet_size == "A4" else 52.0
        row_h = 6.5
        bom_h = min(sheet_h * 0.40, (max(1, int(bom_row_count)) + 1) * row_h)

        title_bounds = [
            sheet_w - border - info_col_w,
            border,
            sheet_w - border,
            border + title_h,
        ]
        bom_bounds = [
            sheet_w - border - info_col_w,
            title_bounds[3] + 2.0,
            sheet_w - border,
            title_bounds[3] + 2.0 + bom_h,
        ]

        ortho_left = left_margin + 16.0
        ortho_right = title_bounds[0] - 18.0
        ortho_bottom = border + 16.0
        ortho_top = sheet_h - border - 16.0
        avail_ortho_w = max(80.0, ortho_right - ortho_left)
        avail_ortho_h = max(80.0, ortho_top - ortho_bottom)

        right_zone_bottom = bom_bounds[3] + 18.0
        right_zone_top = sheet_h - border - 16.0
        avail_right_w = max(60.0, info_col_w - 28.0)
        avail_right_h = max(50.0, right_zone_top - right_zone_bottom - 24.0)

        gap = 24.0
        if requested_scale is not None:
            raw_ratio = float(requested_scale)
            if raw_ratio <= 0.0:
                raise ValueError("scale must be greater than zero")
            std_ratio, s_num, s_den = _nearest_standard_scale(raw_ratio)
            if abs(std_ratio - raw_ratio) > 1.0e-6:
                scale_candidates = [(raw_ratio, raw_ratio, 1.0)]
            else:
                scale_candidates = [(std_ratio, s_num, s_den)]
        else:
            scale_candidates = [item for item in _STANDARD_SCALES if item[0] <= 2.0]

        for scale_ratio, scale_num, scale_den in scale_candidates:
            exp_scale_ratio = scale_ratio
            if include_exploded and (
                ew1 * exp_scale_ratio > avail_right_w
                or eh1 * exp_scale_ratio > avail_right_h
            ):
                exp_target = min(
                    avail_right_w / max(1.0, ew1),
                    avail_right_h / max(1.0, eh1),
                )
                exp_scale_ratio, _, _ = _nearest_standard_scale(
                    min(scale_ratio, max(0.01, exp_target))
                )

            fw, fh = fw1 * scale_ratio, fh1 * scale_ratio
            tw, th = tw1 * scale_ratio, th1 * scale_ratio
            sw, sh = sw1 * scale_ratio, sh1 * scale_ratio
            iw, ih = iw1 * scale_ratio, ih1 * scale_ratio
            ew, eh = ew1 * exp_scale_ratio, eh1 * exp_scale_ratio

            views = {}
            side_view_model = "Left" if projection_name == "first" else "Right"
            col1_w = max(fw, tw)
            col2_w = sw
            col1_cx = ortho_left + col1_w * 0.5 + 4.0
            col2_cx = col1_cx + col1_w * 0.5 + gap + col2_w * 0.5
            col3_left = col2_cx + col2_w * 0.5 + gap

            if include_orthographic:
                if projection_name == "first":
                    row1_h = max(fh, sh)
                    row2_h = max(th, sh if include_section else 0.0)
                    row_top_cy = ortho_top - row1_h * 0.5 - 4.0
                    row_bot_cy = row_top_cy - row1_h * 0.5 - gap - row2_h * 0.5
                    views["front"] = {
                        "model_view": "Front",
                        "position": [round(col1_cx, 2), round(row_top_cy, 2), 0.0],
                        "scale": scale_ratio,
                        "size_2d": [round(fw, 2), round(fh, 2)],
                    }
                    views["top"] = {
                        "model_view": "Top",
                        "position": [round(col1_cx, 2), round(row_bot_cy, 2), 0.0],
                        "scale": scale_ratio,
                        "size_2d": [round(tw, 2), round(th, 2)],
                    }
                    views["side"] = {
                        "model_view": side_view_model,
                        "position": [round(col2_cx, 2), round(row_top_cy, 2), 0.0],
                        "scale": scale_ratio,
                        "size_2d": [round(sw, 2), round(sh, 2)],
                    }
                    aux_slot_cy = row_bot_cy
                else:
                    row1_h = max(th, sh if include_section else 0.0)
                    row2_h = max(fh, sh)
                    row_top_cy = ortho_top - row1_h * 0.5 - 4.0
                    row_bot_cy = row_top_cy - row1_h * 0.5 - gap - row2_h * 0.5
                    views["top"] = {
                        "model_view": "Top",
                        "position": [round(col1_cx, 2), round(row_top_cy, 2), 0.0],
                        "scale": scale_ratio,
                        "size_2d": [round(tw, 2), round(th, 2)],
                    }
                    views["front"] = {
                        "model_view": "Front",
                        "position": [round(col1_cx, 2), round(row_bot_cy, 2), 0.0],
                        "scale": scale_ratio,
                        "size_2d": [round(fw, 2), round(fh, 2)],
                    }
                    views["side"] = {
                        "model_view": side_view_model,
                        "position": [round(col2_cx, 2), round(row_bot_cy, 2), 0.0],
                        "scale": scale_ratio,
                        "size_2d": [round(sw, 2), round(sh, 2)],
                    }
                    aux_slot_cy = row_top_cy

                if include_section:
                    views["section"] = {
                        "model_view": "Section",
                        "position": [round(col2_cx, 2), round(aux_slot_cy, 2), 0.0],
                        "scale": scale_ratio,
                        "size_2d": [round(sw, 2), round(sh, 2)],
                    }
            else:
                row_top_cy = (ortho_top + ortho_bottom) * 0.68
                row_bot_cy = (ortho_top + ortho_bottom) * 0.32
                col3_left = ortho_left

            right_cx = (title_bounds[0] + title_bounds[2]) * 0.5
            right_cy = (right_zone_bottom + right_zone_top) * 0.5
            if include_exploded:
                views["exploded"] = {
                    "model_view": "Isometric",
                    "position": [round(right_cx, 2), round(right_cy, 2), 0.0],
                    "scale": exp_scale_ratio,
                    "size_2d": [round(ew, 2), round(eh, 2)],
                }

            col3_w = max(
                iw if (include_isometric and include_exploded) else 0.0,
                det_diam if include_detail else 0.0,
            )
            col3_cx = col3_left + col3_w * 0.5

            if include_isometric:
                if include_exploded:
                    iso_cy = ortho_top - ih * 0.5 - 4.0
                    views["isometric"] = {
                        "model_view": "Isometric",
                        "position": [round(col3_cx, 2), round(iso_cy, 2), 0.0],
                        "scale": scale_ratio,
                        "size_2d": [round(iw, 2), round(ih, 2)],
                    }
                else:
                    views["isometric"] = {
                        "model_view": "Isometric",
                        "position": [round(right_cx, 2), round(right_cy, 2), 0.0],
                        "scale": scale_ratio,
                        "size_2d": [round(iw, 2), round(ih, 2)],
                    }

            if include_detail:
                detail_scale = scale_ratio * 2.0
                if not include_section and include_orthographic:
                    det_cx, det_cy = col2_cx, row_bot_cy
                else:
                    det_cx = col3_cx
                    det_cy = ortho_bottom + det_diam * 0.5 + 10.0
                views["detail"] = {
                    "model_view": "Detail",
                    "position": [round(det_cx, 2), round(det_cy, 2), 0.0],
                    "scale": detail_scale,
                    "size_2d": [round(det_diam, 2), round(det_diam, 2)],
                }

            # Verify every planned view stays inside sheet margins and does not collide
            named_boxes = [
                ("title_block", title_bounds),
                ("parts_list", bom_bounds),
            ]
            within_sheet = True
            for v_key, v_spec in views.items():
                vx, vy = v_spec["position"][0], v_spec["position"][1]
                vw, vh = v_spec["size_2d"][0], v_spec["size_2d"][1]
                vbox = [vx - vw * 0.5, vy - vh * 0.5, vx + vw * 0.5, vy + vh * 0.5]
                if (
                    vbox[0] < left_margin
                    or vbox[1] < border + 4.0
                    or vbox[2] > sheet_w - border
                    or vbox[3] > sheet_h - border - 4.0
                ):
                    within_sheet = False
                named_boxes.append(("view:%s" % v_key, vbox))

            audit = audit_sheet_collisions(named_boxes, clearance_mm=4.0)
            notes_pos = [
                round(max(left_margin + 8.0, title_bounds[0] - 135.0), 2),
                round(border + title_h - 4.0, 2),
                0.0,
            ]
            candidate_plan = {
                "size": sheet_size,
                "sheet_width_mm": sheet_w,
                "sheet_height_mm": sheet_h,
                "scale": scale_ratio,
                "scale_numerator": scale_num,
                "scale_denominator": scale_den,
                "exploded_scale": exp_scale_ratio,
                "projection": projection_name,
                "title_block_bounds": [round(v, 2) for v in title_bounds],
                "parts_list_bounds": [round(v, 2) for v in bom_bounds],
                "technical_notes_position": notes_pos,
                "views": views,
                "layout_collision_free": audit["collision_free"] and within_sheet,
            }
            chosen = candidate_plan
            if within_sheet and audit["collision_free"]:
                break

        if chosen is not None and chosen.get("layout_collision_free"):
            if size_token != "AUTO" or chosen["scale"] >= 0.2 or sheet_size == "A0":
                break

    return chosen


def _view_bounds_2d(ops, work, view, fallback_center=None, fallback_size=None):
    # 1. Official NXOpen.UF Draw.AskViewBorders when available
    try:
        import NXOpen.UF as UF

        borders = list(UF.UFSession.GetUFSession().Draw.AskViewBorders(view.Tag))
        if len(borders) >= 4:
            x0, y0, x1, y1 = (
                float(borders[0]),
                float(borders[1]),
                float(borders[2]),
                float(borders[3]),
            )
            if x1 > x0 and y1 > y0:
                return [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]
    except Exception:
        pass

    # 2. Custom mock or explicit bounds attribute
    explicit_bounds = getattr(view, "Borders2d", None)
    if explicit_bounds and len(explicit_bounds) == 4:
        return [float(v) for v in explicit_bounds]

    # 3. View origin + scaled projected 3D bounds
    center = fallback_center
    if center is None:
        origin = getattr(view, "Origin", None)
        if origin is not None and hasattr(origin, "X"):
            center = [float(origin.X), float(origin.Y)]
        elif hasattr(view, "GetDrawingReferencePoint"):
            try:
                pt = view.GetDrawingReferencePoint()
                center = [float(pt.X), float(pt.Y)]
            except Exception:
                center = [150.0, 105.0]
        else:
            center = [150.0, 105.0]

    if fallback_size is not None:
        w, h = float(fallback_size[0]), float(fallback_size[1])
    else:
        scale_val = float(getattr(view, "Scale", 1.0) or 1.0)
        geom = collect_assembly_drawing_geometry(ops, work)
        model_view = getattr(view, "ModelViewName", None) or getattr(view, "Name", "Front")
        w, h = _projected_span_mm(geom["bbox"], model_view, scale_val)

    return [
        float(center[0]) - w * 0.5,
        float(center[1]) - h * 0.5,
        float(center[0]) + w * 0.5,
        float(center[1]) + h * 0.5,
    ]


def _resolve_modeling_view(work, model_view_name):
    requested = str(model_view_name or "Front").strip() or "Front"
    for candidate in (requested, requested.title(), requested.upper()):
        try:
            found = work.ModelingViews.FindObject(candidate)
            if found is not None:
                return found, candidate
        except Exception:
            continue
    fallback = work.ModelingViews.WorkView
    return fallback, getattr(fallback, "Name", requested)


def _create_base_view_on_sheet(ops, work, sheet, model_view_name, position, scale_ratio, view_name):
    modeling_view, resolved_view_name = _resolve_modeling_view(work, model_view_name)
    pt = ops.NXOpen.Point3d(*position)

    base_view = None
    # Prefer BaseViewBuilder when exposed on work.DraftingViews, fall back to SheetDraftingViews.CreateBaseView
    drafting_views = getattr(work, "DraftingViews", None)
    if drafting_views is not None and hasattr(drafting_views, "CreateBaseViewBuilder"):
        try:
            import NXOpen.Drawings

            null_base = getattr(getattr(NXOpen.Drawings, "BaseView", None), "Null", None)
            builder = drafting_views.CreateBaseViewBuilder(null_base)
            try:
                if hasattr(builder, "SelectModelView"):
                    builder.SelectModelView.SelectedView = modeling_view
                if hasattr(builder, "Placement") and hasattr(builder.Placement, "Placement"):
                    builder.Placement.Placement.SetValue(None, work.Views.WorkView, pt)
                if hasattr(builder, "Scale"):
                    builder.Scale.Denominator = 1.0
                    builder.Scale.Numerator = float(scale_ratio)
                base_view = builder.Commit()
            finally:
                builder.Destroy()
        except Exception:
            base_view = None

    if base_view is None:
        base_view = sheet.SheetDraftingViews.CreateBaseView(
            modeling_view,
            pt,
            float(scale_ratio),
            False,
        )

    try:
        base_view.SetName(view_name)
    except Exception:
        pass
    try:
        base_view.ModelViewName = resolved_view_name
        base_view.Scale = float(scale_ratio)
    except Exception:
        pass
    return base_view, resolved_view_name


def op_activate_exploded_view(ops, params):
    work = ops._work_part()
    name = ops._safe_object_name(params.get("explosion_name"), "MCP_EXPLODED_VIEW")
    action = str(params.get("action", "show")).strip().lower()
    if action not in ("show", "hide"):
        raise ValueError("action must be 'show' or 'hide'")
    explosion = ops._find_static_explosion(work, name)
    if explosion is None:
        raise ValueError("assembly explosion was not found: %s" % name)

    view_name = params.get("view_name")
    target_view = None
    if view_name:
        sheet = getattr(work.DrawingSheets, "CurrentDrawingSheet", None)
        if sheet is not None:
            try:
                target_view = ops._find_drafting_view(sheet, view_name)
            except Exception:
                target_view = None
        if target_view is None:
            target_view, _ = _resolve_modeling_view(work, view_name)
    else:
        target_view = work.ModelingViews.WorkView

    if action == "show":
        explosion.Show(target_view)
        if bool(params.get("fit_view", True)) and hasattr(target_view, "Fit"):
            try:
                target_view.Fit()
            except Exception:
                pass
    else:
        explosion.Hide(target_view)

    assembly_positions = ops._assembly_position_map(work)
    comp_records = [
        ops._exploded_component_record(item, assembly_positions)
        for item in ops._exploded_components(explosion)
    ]
    moved = [
        item
        for item in comp_records
        if item["translation_distance"] is not None
        and item["translation_distance"] > 1.0e-6
    ]
    return {
        "ok": True,
        "part": work.Leaf,
        "explosion_name": ops._explosion_name(explosion),
        "action": action,
        "target_view": getattr(target_view, "Name", None)
        or getattr(target_view, "JournalIdentifier", None),
        "moved_component_count": len(moved),
    }


def op_create_base_drawing_view(ops, params):
    work = ops._work_part()
    sheet = ops._current_drawing_sheet(work)
    model_view_name = str(params.get("model_view", "Front")).strip() or "Front"
    position = ops._vector3(
        "view_position",
        params.get("view_position"),
        [float(sheet.Length) * 0.35, float(sheet.Height) * 0.55, 0.0],
    )
    sheet_scale = float(getattr(sheet, "Scale", 1.0) or 1.0)
    raw_scale = params.get("scale")
    scale_ratio = (
        ops._finite_positive("scale", raw_scale) if raw_scale is not None else sheet_scale
    )
    view_name = ops._safe_object_name(
        params.get("view_name"), "MCP_%s_VIEW" % model_view_name.upper()
    )
    explosion_name = params.get("explosion_name")

    base_view, resolved_model_view = _create_base_view_on_sheet(
        ops, work, sheet, model_view_name, position, scale_ratio, view_name
    )

    explosion_obj = None
    if explosion_name:
        exp_token = ops._safe_object_name(explosion_name, "MCP_EXPLODED_VIEW")
        explosion_obj = ops._find_static_explosion(work, exp_token)
        if explosion_obj is None:
            raise ValueError("explosion_name was not found: %s" % exp_token)
        explosion_obj.Show(base_view)
    else:
        for exp in ops._static_explosions(work):
            try:
                exp.Hide(base_view)
            except Exception:
                pass

    if hasattr(work, "DraftingViews") and hasattr(work.DraftingViews, "UpdateViews"):
        try:
            work.DraftingViews.UpdateViews([base_view])
        except Exception:
            pass
    work.DrawingSheets.RefreshCurrentSheet()

    geom = collect_assembly_drawing_geometry(ops, work, explosion=explosion_obj)
    fallback_size = _projected_span_mm(geom["bbox"], resolved_model_view, scale_ratio)
    bounds = _view_bounds_2d(
        ops, work, base_view, fallback_center=position[:2], fallback_size=fallback_size
    )
    state = _sheet_state(work, sheet)
    jid = getattr(base_view, "JournalIdentifier", view_name)
    state["view_records"][jid] = {
        "name": getattr(base_view, "Name", view_name),
        "journal_id": jid,
        "kind": "exploded_base" if explosion_obj is not None else "base",
        "model_view": resolved_model_view,
        "scale": scale_ratio,
        "position": position,
        "bounds": bounds,
        "explosion_name": ops._explosion_name(explosion_obj) if explosion_obj is not None else None,
    }
    return {
        "ok": True,
        "part": work.Leaf,
        "sheet_name": getattr(sheet, "Name", None),
        "view_name": getattr(base_view, "Name", view_name),
        "view_journal_id": jid,
        "model_view": resolved_model_view,
        "scale": scale_ratio,
        "view_position": position,
        "view_bounds": [round(v, 2) for v in bounds],
        "explosion_name": ops._explosion_name(explosion_obj) if explosion_obj is not None else None,
        "drafting_view_count": len(list(sheet.GetDraftingViews())),
    }


def op_place_exploded_drawing_view(ops, params):
    work = ops._work_part()
    sheet = ops._current_drawing_sheet(work)
    exp_name = ops._safe_object_name(
        params.get("explosion_name"), "MCP_EXPLODED_VIEW"
    )
    explosion = ops._find_static_explosion(work, exp_name)
    created_explosion = None
    if explosion is None:
        if not bool(params.get("create_if_missing", True)):
            raise ValueError("assembly explosion was not found: %s" % exp_name)
        created_explosion = ops._op_create_exploded_view(
            {
                "name": exp_name,
                "moves": params.get("moves"),
                "component_ids": params.get("component_ids"),
                "auto_distance": params.get("auto_distance"),
                "replace_existing": True,
                "show": False,
                "save": False,
            }
        )
        explosion = ops._find_static_explosion(work, exp_name)
        if explosion is None:
            raise RuntimeError("failed to materialize assembly explosion %s" % exp_name)

    default_pos = [float(sheet.Length) * 0.76, float(sheet.Height) * 0.72, 0.0]
    position = ops._vector3("view_position", params.get("view_position"), default_pos)
    model_view = str(params.get("model_view", "Isometric")).strip() or "Isometric"
    view_name = ops._safe_object_name(
        params.get("view_name"), "MCP_EXPLODED_ISO_VIEW"
    )

    placed = op_create_base_drawing_view(
        ops,
        {
            "model_view": model_view,
            "view_position": position,
            "scale": params.get("scale"),
            "view_name": view_name,
            "explosion_name": exp_name,
        },
    )

    hidden_views = []
    if bool(params.get("hide_in_other_views", True)):
        for other in list(sheet.GetDraftingViews()):
            other_jid = getattr(other, "JournalIdentifier", "")
            if other_jid == placed["view_journal_id"]:
                continue
            try:
                explosion.Hide(other)
                hidden_views.append(getattr(other, "Name", None) or other_jid)
            except Exception:
                pass
        if hidden_views and hasattr(work, "DraftingViews") and hasattr(work.DraftingViews, "UpdateViews"):
            try:
                work.DraftingViews.UpdateViews(list(sheet.GetDraftingViews()))
            except Exception:
                pass

    assembly_positions = ops._assembly_position_map(work)
    moved_components = [
        rec
        for rec in (
            ops._exploded_component_record(item, assembly_positions)
            for item in ops._exploded_components(explosion)
        )
        if rec["translation_distance"] is not None and rec["translation_distance"] > 1.0e-6
    ]
    return {
        **placed,
        "explosion_created": created_explosion is not None,
        "moved_component_count": len(moved_components),
        "non_exploded_views_preserved": hidden_views,
    }


def op_create_section_drawing_view(ops, params):
    work = ops._work_part()
    sheet = ops._current_drawing_sheet(work)
    parent = ops._find_drafting_view(sheet, params.get("parent_view_id"))
    position = ops._vector3("view_position", params.get("view_position"))
    orientation = str(params.get("orientation", "vertical")).strip().lower()
    if orientation not in ("vertical", "horizontal"):
        raise ValueError("orientation must be 'vertical' or 'horizontal'")
    cut_offset = ops._finite_float("cut_offset_mm", params.get("cut_offset_mm", 0.0))
    section_label = ops._safe_object_name(params.get("section_label"), "A")
    view_name = ops._safe_object_name(
        params.get("view_name"), "MCP_SECTION_%s_%s" % (section_label, section_label)
    )

    geom = collect_assembly_drawing_geometry(ops, work)
    center_3d = list(geom["bbox"]["center"])
    if orientation == "vertical":
        center_3d[0] += cut_offset
        step_dir = [1.0, 0.0, 0.0]
        arrow_dir = [-1.0, 0.0, 0.0]
    else:
        center_3d[2] += cut_offset
        step_dir = [0.0, 0.0, 1.0]
        arrow_dir = [0.0, 0.0, -1.0]

    section_view = None
    backend = None
    drafting_views = getattr(work, "DraftingViews", None)
    if drafting_views is not None and hasattr(drafting_views, "CreateSectionViewBuilder"):
        try:
            import NXOpen.Drawings

            null_sec = getattr(getattr(NXOpen.Drawings, "SectionView", None), "Null", None)
            builder = drafting_views.CreateSectionViewBuilder(null_sec)
            try:
                if hasattr(builder, "ParentView") and hasattr(builder.ParentView, "View"):
                    builder.ParentView.View.Value = parent
                if hasattr(builder, "ViewPlacement") and hasattr(builder.ViewPlacement, "Placement"):
                    builder.ViewPlacement.Placement.SetValue(
                        None, work.Views.WorkView, ops.NXOpen.Point3d(*position)
                    )
                section_view = builder.Commit()
                backend = "SectionViewBuilder"
            finally:
                builder.Destroy()
        except Exception:
            section_view = None

    if section_view is None:
        try:
            import NXOpen.UF as UF

            uf = UF.UFSession.GetUFSession()
            sx_tag = uf.Draw.CreateSimpleSxview(
                sheet.Tag,
                float(getattr(parent, "Scale", 1.0) or 1.0),
                step_dir,
                arrow_dir,
                parent.Tag,
                center_3d,
                [position[0], position[1]],
            )
            section_view = ops.NXOpen.TaggedObjectManager.GetTaggedObject(sx_tag)
            backend = "UF.Draw.CreateSimpleSxview"
        except Exception:
            section_view = None

    if section_view is None and hasattr(sheet.SheetDraftingViews, "CreateSectionView"):
        section_view = sheet.SheetDraftingViews.CreateSectionView(
            parent,
            ops.NXOpen.Point3d(*position),
            orientation,
            cut_offset,
            section_label,
        )
        backend = "SheetDraftingViews.CreateSectionView"

    if section_view is None:
        raise RuntimeError(
            "NX failed to create section view from parent %s" % parent.JournalIdentifier
        )

    try:
        section_view.SetName(view_name)
    except Exception:
        pass
    work.DrawingSheets.RefreshCurrentSheet()

    parent_bounds = _view_bounds_2d(ops, work, parent)
    fallback_size = [
        max(12.0, parent_bounds[2] - parent_bounds[0]),
        max(12.0, parent_bounds[3] - parent_bounds[1]),
    ]
    bounds = _view_bounds_2d(
        ops, work, section_view, fallback_center=position[:2], fallback_size=fallback_size
    )
    state = _sheet_state(work, sheet)
    jid = getattr(section_view, "JournalIdentifier", view_name)
    state["view_records"][jid] = {
        "name": getattr(section_view, "Name", view_name),
        "journal_id": jid,
        "kind": "section",
        "section_label": "%s-%s" % (section_label, section_label),
        "orientation": orientation,
        "parent_view_journal_id": parent.JournalIdentifier,
        "scale": float(getattr(parent, "Scale", 1.0) or 1.0),
        "position": position,
        "bounds": bounds,
    }
    return {
        "ok": True,
        "part": work.Leaf,
        "sheet_name": getattr(sheet, "Name", None),
        "parent_view_journal_id": parent.JournalIdentifier,
        "view_name": getattr(section_view, "Name", view_name),
        "view_journal_id": jid,
        "section_label": "%s-%s" % (section_label, section_label),
        "orientation": orientation,
        "cut_offset_mm": cut_offset,
        "backend": backend,
        "view_position": position,
        "view_bounds": [round(v, 2) for v in bounds],
        "drafting_view_count": len(list(sheet.GetDraftingViews())),
    }


def op_create_detail_drawing_view(ops, params):
    work = ops._work_part()
    sheet = ops._current_drawing_sheet(work)
    parent = ops._find_drafting_view(sheet, params.get("parent_view_id"))
    parent_bounds = _view_bounds_2d(ops, work, parent)
    parent_center = [
        (parent_bounds[0] + parent_bounds[2]) * 0.5,
        (parent_bounds[1] + parent_bounds[3]) * 0.5,
        0.0,
    ]
    center_pos = ops._vector3(
        "center_position", params.get("center_position"), parent_center
    )
    radius_mm = ops._finite_positive("radius_mm", params.get("radius_mm", 15.0))
    view_pos = ops._vector3("view_position", params.get("view_position"))
    parent_scale = float(getattr(parent, "Scale", 1.0) or 1.0)
    raw_scale = params.get("scale")
    detail_scale = (
        ops._finite_positive("scale", raw_scale)
        if raw_scale is not None
        else parent_scale * 2.0
    )
    detail_label = ops._safe_object_name(params.get("detail_label"), "B")
    view_name = ops._safe_object_name(
        params.get("view_name"), "MCP_DETAIL_%s" % detail_label
    )

    detail_view = None
    backend = None
    boundary_pt = [center_pos[0] + radius_mm, center_pos[1], 0.0]

    drafting_views = getattr(work, "DraftingViews", None)
    if drafting_views is not None and hasattr(drafting_views, "CreateDetailViewBuilder"):
        try:
            import NXOpen.Drawings

            null_det = getattr(getattr(NXOpen.Drawings, "DetailView", None), "Null", None)
            builder = drafting_views.CreateDetailViewBuilder(null_det)
            try:
                if hasattr(builder, "Parent") and hasattr(builder.Parent, "View"):
                    builder.Parent.View.Value = parent
                if hasattr(builder, "Origin"):
                    builder.Origin = ops.NXOpen.Point3d(*center_pos)
                if hasattr(builder, "BoundaryPoint1"):
                    builder.BoundaryPoint1 = ops.NXOpen.Point3d(*boundary_pt)
                if hasattr(builder, "Scale"):
                    builder.Scale.Denominator = 1.0
                    builder.Scale.Numerator = detail_scale
                if hasattr(builder, "Placement") and hasattr(builder.Placement, "Placement"):
                    builder.Placement.Placement.SetValue(
                        None, work.Views.WorkView, ops.NXOpen.Point3d(*view_pos)
                    )
                detail_view = builder.Commit()
                backend = "DetailViewBuilder"
            finally:
                builder.Destroy()
        except Exception:
            detail_view = None

    if detail_view is None:
        try:
            import NXOpen.UF as UF

            uf = UF.UFSession.GetUFSession()
            det_tag = uf.Draw.CreateCircularDetailView(
                sheet.Tag,
                parent.Tag,
                detail_scale,
                [center_pos[0], center_pos[1]],
                [boundary_pt[0], boundary_pt[1]],
                [view_pos[0], view_pos[1]],
            )
            detail_view = ops.NXOpen.TaggedObjectManager.GetTaggedObject(det_tag)
            backend = "UF.Draw.CreateCircularDetailView"
        except Exception:
            detail_view = None

    if detail_view is None and hasattr(sheet.SheetDraftingViews, "CreateDetailView"):
        detail_view = sheet.SheetDraftingViews.CreateDetailView(
            parent,
            ops.NXOpen.Point3d(*center_pos),
            radius_mm,
            detail_scale,
            ops.NXOpen.Point3d(*view_pos),
            detail_label,
        )
        backend = "SheetDraftingViews.CreateDetailView"

    if detail_view is None:
        raise RuntimeError(
            "NX failed to create circular detail view from parent %s"
            % parent.JournalIdentifier
        )

    try:
        detail_view.SetName(view_name)
    except Exception:
        pass
    work.DrawingSheets.RefreshCurrentSheet()

    magnification = detail_scale / max(1.0e-6, parent_scale)
    diam_2d = radius_mm * 2.0 * magnification
    bounds = _view_bounds_2d(
        ops,
        work,
        detail_view,
        fallback_center=view_pos[:2],
        fallback_size=[diam_2d, diam_2d],
    )
    state = _sheet_state(work, sheet)
    jid = getattr(detail_view, "JournalIdentifier", view_name)
    state["view_records"][jid] = {
        "name": getattr(detail_view, "Name", view_name),
        "journal_id": jid,
        "kind": "detail",
        "detail_label": detail_label,
        "parent_view_journal_id": parent.JournalIdentifier,
        "scale": detail_scale,
        "radius_mm": radius_mm,
        "position": view_pos,
        "bounds": bounds,
    }
    return {
        "ok": True,
        "part": work.Leaf,
        "sheet_name": getattr(sheet, "Name", None),
        "parent_view_journal_id": parent.JournalIdentifier,
        "view_name": getattr(detail_view, "Name", view_name),
        "view_journal_id": jid,
        "detail_label": detail_label,
        "radius_mm": radius_mm,
        "scale": detail_scale,
        "backend": backend,
        "view_position": view_pos,
        "view_bounds": [round(v, 2) for v in bounds],
        "drafting_view_count": len(list(sheet.GetDraftingViews())),
    }


def extract_assembly_bom_items(ops, work, scope="top_level"):
    scope_token = str(scope or "top_level").strip().lower()
    if scope_token not in ("top_level", "leaves_only"):
        raise ValueError("scope must be 'top_level' or 'leaves_only'")
    components = _leaf_or_top_components(work, scope=scope_token)
    if not components:
        part_leaf = str(getattr(work, "Leaf", "PART_1") or "PART_1")
        return [
            {
                "item_number": 1,
                "part_no": part_leaf,
                "part_name": _read_string_attribute(
                    work, ("PART_NAME", "TITLE", "DB_PART_NAME"), part_leaf
                ),
                "quantity": 1,
                "material": _read_string_attribute(
                    work, ("MATERIAL", "MAT"), "-"
                ),
                "remark": _read_string_attribute(
                    work, ("REMARK", "DESCRIPTION"), ""
                ),
                "component_ids": [],
                "representative_component_id": None,
            }
        ]

    grouped = {}
    ordered_keys = []
    for comp in components:
        proto = getattr(comp, "Prototype", None)
        proto_leaf = getattr(proto, "Leaf", None)
        comp_display = getattr(comp, "DisplayName", None) or getattr(comp, "Name", "COMP")
        part_key = str(proto_leaf or comp_display).strip()
        if part_key not in grouped:
            ordered_keys.append(part_key)
            part_no = _read_string_attribute(
                proto or comp,
                ("DB_PART_NO", "PART_NO", "PART_NUMBER"),
                part_key,
            )
            part_name = _read_string_attribute(
                proto or comp,
                ("DB_PART_NAME", "PART_NAME", "TITLE", "DESCRIPTION"),
                part_key,
            )
            material = _read_string_attribute(
                proto or comp, ("MATERIAL", "MAT"), "-"
            )
            remark = _read_string_attribute(
                proto or comp, ("REMARK", "NOTES"), ""
            )
            grouped[part_key] = {
                "part_no": part_no,
                "part_name": part_name,
                "quantity": 0,
                "material": material,
                "remark": remark,
                "component_ids": [],
                "components": [],
            }
        entry = grouped[part_key]
        entry["quantity"] += 1
        comp_id = getattr(comp, "Name", None) or getattr(comp, "JournalIdentifier", part_key)
        entry["component_ids"].append(comp_id)
        entry["components"].append(comp)

    bom_items = []
    for idx, key in enumerate(ordered_keys, start=1):
        entry = grouped[key]
        for comp in entry["components"]:
            setter = getattr(comp, "SetUserAttribute", None)
            if callable(setter):
                try:
                    update_opt = getattr(
                        getattr(ops.NXOpen, "Update", None),
                        "Option",
                        None,
                    )
                    later = getattr(update_opt, "Later", None)
                    if later is not None:
                        setter("CALLOUT", -1, str(idx), later)
                except Exception:
                    pass
        bom_items.append(
            {
                "item_number": idx,
                "part_no": entry["part_no"],
                "part_name": entry["part_name"],
                "quantity": entry["quantity"],
                "material": entry["material"],
                "remark": entry["remark"],
                "component_ids": entry["component_ids"],
                "representative_component_id": entry["component_ids"][0],
            }
        )
    return bom_items


def op_create_drawing_parts_list(ops, params):
    work = ops._work_part()
    sheet = ops._current_drawing_sheet(work)
    scope = str(params.get("scope", "top_level")).strip().lower()
    direction = str(params.get("direction", "up")).strip().lower()
    if direction not in ("up", "down"):
        raise ValueError("direction must be 'up' or 'down'")
    table_name = ops._safe_object_name(params.get("table_name"), "MCP_PARTS_LIST")

    bom_items = extract_assembly_bom_items(ops, work, scope=scope)
    headers = params.get("columns") or [
        "ITEM",
        "PART NO",
        "PART NAME",
        "QTY",
        "MATERIAL",
        "REMARK",
    ]
    col_widths = [14.0, 42.0, 48.0, 14.0, 32.0, 30.0]
    if len(col_widths) < len(headers):
        col_widths.extend([25.0] * (len(headers) - len(col_widths)))
    col_widths = col_widths[: len(headers)]
    total_w = sum(col_widths)
    row_h = 6.5
    total_h = row_h * (len(bom_items) + 1)

    sheet_w = float(sheet.Length)
    sheet_h = float(sheet.Height)
    border = 10.0
    title_h = 42.0 if sheet_w <= 310.0 else 52.0
    default_pos = (
        [sheet_w - border - total_w, border + title_h + 2.0 + total_h, 0.0]
        if direction == "up"
        else [sheet_w - border - total_w, sheet_h - border, 0.0]
    )
    anchor = ops._vector3("position", params.get("position"), default_pos)

    rows_matrix = []
    if direction == "up":
        # GB convention: item 1 sits directly above title block, headers or highest item on top
        for item in reversed(bom_items):
            rows_matrix.append(
                [
                    str(item["item_number"]),
                    str(item["part_no"]),
                    str(item["part_name"]),
                    str(item["quantity"]),
                    str(item["material"]),
                    str(item["remark"]),
                ][: len(headers)]
            )
        rows_matrix.append([str(h) for h in headers])
    else:
        rows_matrix.append([str(h) for h in headers])
        for item in bom_items:
            rows_matrix.append(
                [
                    str(item["item_number"]),
                    str(item["part_no"]),
                    str(item["part_name"]),
                    str(item["quantity"]),
                    str(item["material"]),
                    str(item["remark"]),
                ][: len(headers)]
            )

    backend = None
    table_journal_id = None
    try:
        import NXOpen.UF as UF

        uf = UF.UFSession.GetUFSession()
        if hasattr(uf, "Tabnot"):
            sec_prefs = UF.Tabnot.SectionPrefs()
            uf.Tabnot.AskDefaultSectionPrefs(sec_prefs)
            tabnot_tag = uf.Tabnot.Create(sec_prefs, anchor)
            existing_rows = int(uf.Tabnot.AskNmRows(tabnot_tag))
            existing_cols = int(uf.Tabnot.AskNmColumns(tabnot_tag))
            for idx in range(existing_cols, len(headers)):
                col_tag = uf.Tabnot.CreateColumn(col_widths[idx])
                uf.Tabnot.AddColumn(tabnot_tag, col_tag, UF.Tabnot.Append)
            for idx in range(min(existing_cols, len(headers))):
                col_tag = uf.Tabnot.AskNthColumn(tabnot_tag, idx)
                uf.Tabnot.SetColumnWidth(col_tag, col_widths[idx])
            for _ in range(existing_rows, len(rows_matrix)):
                row_tag = uf.Tabnot.CreateRow(row_h)
                uf.Tabnot.AddRow(tabnot_tag, row_tag, UF.Tabnot.Append)
            for r_idx, row_vals in enumerate(rows_matrix):
                row_tag = uf.Tabnot.AskNthRow(tabnot_tag, r_idx)
                for c_idx, cell_val in enumerate(row_vals):
                    col_tag = uf.Tabnot.AskNthColumn(tabnot_tag, c_idx)
                    cell_tag = uf.Tabnot.AskCellAtRowCol(row_tag, col_tag)
                    uf.Tabnot.SetCellText(cell_tag, str(cell_val))
            tab_obj = ops.NXOpen.TaggedObjectManager.GetTaggedObject(tabnot_tag)
            if tab_obj is not None:
                try:
                    tab_obj.SetName(table_name)
                except Exception:
                    pass
                table_journal_id = getattr(tab_obj, "JournalIdentifier", table_name)
            else:
                table_journal_id = "TABNOT_%s" % tabnot_tag
            backend = "UF.Tabnot"
    except Exception:
        backend = None

    if backend is None:
        formatted_lines = [
            " | ".join(str(cell).ljust(8) for cell in row)
            for row in rows_matrix
        ]
        note_res = ops._op_create_drafting_note(
            {
                "lines": formatted_lines,
                "position": anchor,
                "note_name": table_name,
            }
        )
        backend = "DraftingNoteTable"
        table_journal_id = note_res["note_journal_id"]

    table_bounds = [
        anchor[0],
        anchor[1] - total_h,
        anchor[0] + total_w,
        anchor[1],
    ]
    state = _sheet_state(work, sheet)
    state["bom_items"] = bom_items
    state["parts_list_bounds"] = table_bounds

    return {
        "ok": True,
        "part": work.Leaf,
        "sheet_name": getattr(sheet, "Name", None),
        "table_name": table_name,
        "table_journal_id": table_journal_id,
        "backend": backend,
        "scope": scope,
        "direction": direction,
        "columns": list(headers),
        "item_count": len(bom_items),
        "total_component_quantity": sum(item["quantity"] for item in bom_items),
        "bom_items": bom_items,
        "table_bounds": [round(v, 2) for v in table_bounds],
    }


def _project_3d_to_view_2d(point_3d, model_centroid_3d, view_center_2d, u_axis, v_axis, scale_ratio):
    rel = [float(point_3d[i]) - float(model_centroid_3d[i]) for i in range(3)]
    du = _dot3(rel, u_axis) * float(scale_ratio)
    dv = _dot3(rel, v_axis) * float(scale_ratio)
    return [float(view_center_2d[0]) + du, float(view_center_2d[1]) + dv]


def _compute_non_overlapping_balloon_positions(
    anchors_2d,
    view_bounds,
    sheet_size_2d,
    balloon_size=8.0,
    margin_mm=16.0,
):
    """Place balloons in polar order around view_bounds with guaranteed non-overlapping spacing."""
    count = len(anchors_2d)
    if count == 0:
        return []
    cx = (view_bounds[0] + view_bounds[2]) * 0.5
    cy = (view_bounds[1] + view_bounds[3]) * 0.5
    half_w = max(14.0, (view_bounds[2] - view_bounds[0]) * 0.5 + float(margin_mm))
    half_h = max(14.0, (view_bounds[3] - view_bounds[1]) * 0.5 + float(margin_mm))
    min_spacing = max(float(balloon_size) * 1.45, 11.0)

    # Ensure ellipse circumference is large enough for all balloons without collision
    approx_circumference = math.pi * (1.5 * (half_w + half_h) - math.sqrt(half_w * half_h))
    needed_circumference = count * min_spacing * 1.25
    if needed_circumference > approx_circumference and approx_circumference > 1.0:
        factor = needed_circumference / approx_circumference
        half_w *= factor
        half_h *= factor

    indexed = []
    for idx, pt in enumerate(anchors_2d):
        dx = float(pt[0]) - cx
        dy = float(pt[1]) - cy
        angle = math.atan2(dy, dx) if (abs(dx) > 1.0e-6 or abs(dy) > 1.0e-6) else (2.0 * math.pi * idx / max(1, count))
        indexed.append((angle, idx))
    indexed.sort(key=lambda item: item[0])

    # Assign angular slots preserving polar order so leaders never cross
    min_dtheta = min(2.0 * math.pi / max(count, 1), min_spacing / max(18.0, min(half_w, half_h)))
    angles = [item[0] for item in indexed]
    for k in range(1, count):
        if angles[k] - angles[k - 1] < min_dtheta:
            angles[k] = angles[k - 1] + min_dtheta
    # Wrap-around spacing check
    if count > 1 and (angles[0] + 2.0 * math.pi) - angles[-1] < min_dtheta:
        start_theta = angles[0]
        step = 2.0 * math.pi / count
        angles = [start_theta + k * step for k in range(count)]

    sheet_w, sheet_h = float(sheet_size_2d[0]), float(sheet_size_2d[1])
    pad = max(12.0, float(balloon_size))
    placed_by_idx = {}
    for slot_angle, (_, orig_idx) in zip(angles, indexed):
        bx = cx + half_w * math.cos(slot_angle)
        by = cy + half_h * math.sin(slot_angle)
        bx = min(max(pad, bx), max(pad, sheet_w - pad))
        by = min(max(pad, by), max(pad, sheet_h - pad))
        placed_by_idx[orig_idx] = [round(bx, 2), round(by, 2), 0.0]

    # Secondary relaxation pass in case sheet-edge clamping pushed two balloons close
    ordered_indices = [item[1] for item in indexed]
    for _ in range(4):
        moved_any = False
        for i in range(len(ordered_indices)):
            ia = ordered_indices[i]
            for j in range(i + 1, len(ordered_indices)):
                ib = ordered_indices[j]
                pa, pb = placed_by_idx[ia], placed_by_idx[ib]
                dx = pb[0] - pa[0]
                dy = pb[1] - pa[1]
                dist = math.hypot(dx, dy)
                if dist < min_spacing:
                    moved_any = True
                    ux, uy = (
                        (dx / dist, dy / dist)
                        if dist > 1.0e-6
                        else (0.0, 1.0)
                    )
                    push = (min_spacing - dist) * 0.55
                    pa[0] = round(min(max(pad, pa[0] - ux * push), sheet_w - pad), 2)
                    pa[1] = round(min(max(pad, pa[1] - uy * push), sheet_h - pad), 2)
                    pb[0] = round(min(max(pad, pb[0] + ux * push), sheet_w - pad), 2)
                    pb[1] = round(min(max(pad, pb[1] + uy * push), sheet_h - pad), 2)
        if not moved_any:
            break

    return [placed_by_idx[i] for i in range(count)]


def _create_single_balloon(
    ops,
    work,
    view,
    item_number,
    quantity,
    balloon_pos,
    attach_obj,
    attach_point_3d,
    balloon_size,
    include_quantity,
    symbol_name,
):
    annotations = getattr(work, "Annotations", None)
    id_symbols = getattr(annotations, "IdSymbols", None) if annotations is not None else None
    if id_symbols is not None and hasattr(id_symbols, "CreateIdSymbolBuilder"):
        import NXOpen.Annotations

        null_sym = getattr(
            getattr(NXOpen.Annotations, "IdSymbol", None), "Null", None
        )
        builder = id_symbols.CreateIdSymbolBuilder(null_sym)
        try:
            sym_types = getattr(
                getattr(NXOpen.Annotations, "IdSymbolBuilder", None),
                "SymbolTypes",
                None,
            )
            if sym_types is not None:
                builder.Type = (
                    getattr(sym_types, "DividedCircle", sym_types.Circle)
                    if include_quantity
                    else sym_types.Circle
                )
            builder.UpperText = str(item_number)
            if include_quantity and hasattr(builder, "LowerText"):
                builder.LowerText = "%sx" % quantity
            if hasattr(builder, "Size"):
                builder.Size = float(balloon_size)
            builder.Origin.OriginPoint = ops.NXOpen.Point3d(*balloon_pos)

            if (
                attach_obj is not None
                and hasattr(annotations, "CreateLeaderData")
                and hasattr(builder, "Leader")
            ):
                leader_data = annotations.CreateLeaderData()
                leader_data.Leader.SetValue(
                    attach_obj,
                    view,
                    ops.NXOpen.Point3d(*attach_point_3d),
                )
                builder.Leader.Leaders.Append(leader_data)

            symbol = builder.Commit()
            try:
                symbol.SetName(symbol_name)
            except Exception:
                pass
            return {
                "backend": "IdSymbolBuilder",
                "journal_id": getattr(symbol, "JournalIdentifier", symbol_name),
            }
        finally:
            builder.Destroy()

    label = (
        "(%s/%sx)" % (item_number, quantity)
        if include_quantity
        else "(%s)" % item_number
    )
    note = ops._op_create_drafting_note(
        {
            "lines": [label],
            "position": balloon_pos,
            "note_name": symbol_name,
        }
    )
    return {
        "backend": "DraftingNoteFallback",
        "journal_id": note["note_journal_id"],
    }


def op_create_drawing_auto_balloons(ops, params):
    work = ops._work_part()
    sheet = ops._current_drawing_sheet(work)
    state = _sheet_state(work, sheet)

    view_id = params.get("view_id")
    if not view_id:
        # Prefer an exploded view on the sheet if present, otherwise first drafting view
        for jid, rec in state["view_records"].items():
            if rec.get("kind") == "exploded_base":
                view_id = jid
                break
    view = ops._find_drafting_view(sheet, view_id)
    view_jid = getattr(view, "JournalIdentifier", "")
    cached_view = state["view_records"].get(view_jid, {})

    exp_name = params.get("explosion_name") or cached_view.get("explosion_name")
    explosion = ops._find_static_explosion(work, exp_name) if exp_name else None

    balloon_size = ops._finite_positive(
        "balloon_size", params.get("balloon_size", 8.0)
    )
    margin_mm = ops._finite_positive("margin_mm", params.get("margin_mm", 16.0))
    include_qty = bool(params.get("include_quantity", False))

    bom_items = (
        params.get("bom_items")
        or state["bom_items"]
        or extract_assembly_bom_items(ops, work, scope="top_level")
    )
    geom = collect_assembly_drawing_geometry(ops, work, explosion=explosion)
    comp_by_name = {}
    for comp_rec in geom["components"]:
        for key in (comp_rec["name"], comp_rec["display_name"], comp_rec["journal_id"]):
            if key:
                comp_by_name[str(key)] = comp_rec

    view_bounds = cached_view.get("bounds") or _view_bounds_2d(ops, work, view)
    view_center = [
        (view_bounds[0] + view_bounds[2]) * 0.5,
        (view_bounds[1] + view_bounds[3]) * 0.5,
    ]
    scale_val = float(
        cached_view.get("scale") or getattr(view, "Scale", None) or getattr(sheet, "Scale", 1.0) or 1.0
    )
    model_view_name = cached_view.get("model_view") or getattr(view, "ModelViewName", "Isometric")
    u_axis, v_axis = _view_axes_for_name(model_view_name, view)

    anchors_2d = []
    targets = []
    for item in bom_items:
        rep_id = item.get("representative_component_id")
        comp_rec = comp_by_name.get(str(rep_id)) if rep_id else None
        if comp_rec is None and item.get("component_ids"):
            for cid in item["component_ids"]:
                if str(cid) in comp_by_name:
                    comp_rec = comp_by_name[str(cid)]
                    break
        if comp_rec is not None:
            pt_3d = comp_rec["centroid"]
            attach_obj = (
                comp_rec["edges"][0]["object"]
                if comp_rec["edges"]
                else comp_rec["component"]
            )
            attach_3d = (
                comp_rec["edges"][0]["midpoint"] if comp_rec["edges"] else pt_3d
            )
        else:
            pt_3d = geom["bbox"]["center"]
            attach_obj = geom["edges"][0]["object"] if geom["edges"] else None
            attach_3d = geom["edges"][0]["midpoint"] if geom["edges"] else pt_3d
        proj_2d = _project_3d_to_view_2d(
            pt_3d, geom["bbox"]["center"], view_center, u_axis, v_axis, scale_val
        )
        anchors_2d.append(proj_2d)
        targets.append((item, attach_obj, attach_3d, proj_2d))

    positions = _compute_non_overlapping_balloon_positions(
        anchors_2d,
        view_bounds,
        [float(sheet.Length), float(sheet.Height)],
        balloon_size=balloon_size,
        margin_mm=margin_mm,
    )

    balloons = []
    for pos, (item, attach_obj, attach_3d, anchor_2d) in zip(positions, targets):
        item_no = int(item["item_number"])
        qty = int(item.get("quantity", 1))
        sym_name = "MCP_BALLOON_%02d" % item_no
        created = _create_single_balloon(
            ops,
            work,
            view,
            item_no,
            qty,
            pos,
            attach_obj,
            attach_3d,
            balloon_size,
            include_qty,
            sym_name,
        )
        balloons.append(
            {
                "item_number": item_no,
                "part_no": item.get("part_no"),
                "part_name": item.get("part_name"),
                "quantity": qty,
                "component_id": item.get("representative_component_id"),
                "balloon_position": pos,
                "projected_anchor_2d": [round(anchor_2d[0], 2), round(anchor_2d[1], 2)],
                "leader_attach_3d": [round(v, 3) for v in attach_3d],
                "journal_id": created["journal_id"],
                "backend": created["backend"],
            }
        )

    work.DrawingSheets.RefreshCurrentSheet()
    state["balloons"] = balloons

    # Verify balloon-to-balloon separation
    min_center_dist = None
    for i in range(len(balloons)):
        for j in range(i + 1, len(balloons)):
            pa = balloons[i]["balloon_position"]
            pb = balloons[j]["balloon_position"]
            d = math.hypot(pb[0] - pa[0], pb[1] - pa[1])
            min_center_dist = d if min_center_dist is None else min(min_center_dist, d)

    collision_free = min_center_dist is None or min_center_dist >= balloon_size * 0.95
    return {
        "ok": True,
        "part": work.Leaf,
        "sheet_name": getattr(sheet, "Name", None),
        "view_journal_id": view_jid,
        "explosion_name": ops._explosion_name(explosion) if explosion is not None else None,
        "balloon_count": len(balloons),
        "balloon_size": balloon_size,
        "min_center_distance_mm": round(min_center_dist, 2) if min_center_dist is not None else None,
        "collision_free": collision_free,
        "balloons": balloons,
    }


def _select_extreme_edges_along_axis(edge_records, axis_vec, perp_vec=None):
    """Find distinct occurrence edges at the minimum and maximum extremes along axis_vec."""
    if len(edge_records) < 2:
        return None, None
    # Prefer edges perpendicular to the measurement axis (true boundary lines in that view)
    scored = []
    for rec in edge_records:
        u0 = _dot3(rec["start"], axis_vec)
        u1 = _dot3(rec["end"], axis_vec)
        um = _dot3(rec["midpoint"], axis_vec)
        perp_score = (
            abs(_dot3(rec["direction"], perp_vec))
            if perp_vec is not None
            else (1.0 - abs(_dot3(rec["direction"], axis_vec)))
        )
        scored.append((min(u0, u1), max(u0, u1), um, perp_score, rec))

    min_edge = min(scored, key=lambda item: (round(item[0], 3), -round(item[3], 2)))[4]
    max_candidates = [
        item for item in scored if int(item[4]["tag"]) != int(min_edge["tag"])
    ]
    if not max_candidates:
        return None, None
    max_edge = max(max_candidates, key=lambda item: (round(item[1], 3), round(item[3], 2)))[4]
    return min_edge, max_edge


def _place_associative_edge_dimension(
    ops,
    work,
    view,
    first_edge_rec,
    second_edge_rec,
    measurement,
    position,
    dimension_name,
    appended_text=None,
    prefix_text=None,
):
    import NXOpen.Annotations

    create_methods = {
        "horizontal": work.Dimensions.CreateHorizontalDimension,
        "vertical": work.Dimensions.CreateVerticalDimension,
        "point_to_point": work.Dimensions.CreateParallelDimension,
        "perpendicular": work.Dimensions.CreatePerpendicularDimension,
    }
    if measurement not in create_methods:
        raise ValueError(
            "measurement must be horizontal, vertical, point_to_point, or perpendicular"
        )
    if hasattr(work, "DraftingViews") and hasattr(work.DraftingViews, "UpdateViews"):
        try:
            work.DraftingViews.UpdateViews([view])
        except Exception:
            pass

    dimension_data = work.Annotations.NewDimensionData()
    first_assoc = work.Annotations.NewAssociativity()
    second_assoc = work.Annotations.NewAssociativity()
    try:
        for assoc, rec in (
            (first_assoc, first_edge_rec),
            (second_assoc, second_edge_rec),
        ):
            assoc.FirstObject = rec["object"]
            assoc.SecondObject = None
            assoc.ObjectView = view
            assoc.PickPoint = ops.NXOpen.Point3d(*rec["midpoint"])
            assoc.PointOption = NXOpen.Annotations.AssociativityPointOption.OnCurve
            assoc.LineOption = NXOpen.Annotations.AssociativityLineOption.NotSet
        dimension_data.SetAssociativity(1, [first_assoc])
        dimension_data.SetAssociativity(2, [second_assoc])
        dimension = create_methods[measurement](
            dimension_data, ops.NXOpen.Point3d(*position)
        )
        try:
            dimension.SetName(dimension_name)
        except Exception:
            pass

        if appended_text or prefix_text:
            applied_appended = False
            if hasattr(dimension, "GetAppendedText") and hasattr(dimension, "SetAppendedText"):
                try:
                    app = dimension.GetAppendedText()
                    if prefix_text and hasattr(app, "SetBeforeText"):
                        app.SetBeforeText([str(prefix_text)])
                    if appended_text and hasattr(app, "SetAfterText"):
                        app.SetAfterText([str(appended_text)])
                    dimension.SetAppendedText(app)
                    applied_appended = True
                except Exception:
                    applied_appended = False
            if not applied_appended:
                try:
                    dimension.AppendedAfterText = str(appended_text or "")
                    dimension.AppendedBeforeText = str(prefix_text or "")
                except Exception:
                    pass
    finally:
        dimension_data.Dispose()
        first_assoc.Dispose()
        second_assoc.Dispose()

    computed = getattr(dimension, "ComputedSize", None)
    if computed is None:
        u_axis, v_axis = _view_axes_for_name(
            getattr(view, "ModelViewName", "Front"), view
        )
        if measurement == "horizontal":
            computed = abs(_dot3(second_edge_rec["midpoint"], u_axis) - _dot3(first_edge_rec["midpoint"], u_axis))
        elif measurement == "vertical":
            computed = abs(_dot3(second_edge_rec["midpoint"], v_axis) - _dot3(first_edge_rec["midpoint"], v_axis))
        else:
            computed = math.sqrt(
                sum(
                    (second_edge_rec["midpoint"][k] - first_edge_rec["midpoint"][k]) ** 2
                    for k in range(3)
                )
            )
    return {
        "dimension_name": getattr(dimension, "Name", dimension_name),
        "dimension_journal_id": getattr(dimension, "JournalIdentifier", dimension_name),
        "view_journal_id": getattr(view, "JournalIdentifier", None),
        "measurement": measurement,
        "computed_size": round(float(computed), 4),
        "prefix": prefix_text,
        "fit_tolerance": appended_text,
        "position": [round(float(v), 2) for v in position],
    }


def _find_view_by_role(ops, sheet, state, explicit_id, role_keywords):
    if explicit_id:
        return ops._find_drafting_view(sheet, explicit_id)
    views = list(sheet.GetDraftingViews())
    for view in views:
        jid = getattr(view, "JournalIdentifier", "")
        rec = state["view_records"].get(jid, {})
        if rec.get("kind") == "exploded_base":
            continue
        hay = " ".join(
            str(x or "").lower()
            for x in (
                rec.get("model_view"),
                getattr(view, "ModelViewName", None),
                getattr(view, "Name", None),
            )
        )
        if any(kw in hay for kw in role_keywords):
            return view
    return None


def op_create_assembly_drawing_dimensions(ops, params):
    work = ops._work_part()
    sheet = ops._current_drawing_sheet(work)
    state = _sheet_state(work, sheet)
    margin_mm = ops._finite_positive("margin_mm", params.get("margin_mm", 12.0))
    include_overall = bool(params.get("include_overall", True))

    geom = collect_assembly_drawing_geometry(ops, work, explosion=None)
    all_edges = geom["edges"]
    if len(all_edges) < 2:
        raise RuntimeError(
            "At least two model/component edges are required to create associative assembly dimensions"
        )

    front_view = _find_view_by_role(
        ops, sheet, state, params.get("front_view_id"), ("front", "base")
    )
    if front_view is None:
        views = list(sheet.GetDraftingViews())
        if not views:
            raise ValueError("the current drawing sheet contains no drafting views")
        front_view = views[0]
    top_view = _find_view_by_role(
        ops, sheet, state, params.get("top_view_id"), ("top",)
    )
    side_view = _find_view_by_role(
        ops, sheet, state, params.get("side_view_id"), ("left", "right", "side")
    )

    placed_overall = []
    placed_fits = []
    tier_counts = {}

    def next_offset(view_jid, side_key):
        key = (view_jid, side_key)
        tier = tier_counts.get(key, 0)
        tier_counts[key] = tier + 1
        return margin_mm + tier * 9.0

    if include_overall:
        f_jid = getattr(front_view, "JournalIdentifier", "FRONT")
        f_rec = state["view_records"].get(f_jid, {})
        f_bounds = f_rec.get("bounds") or _view_bounds_2d(ops, work, front_view)
        f_model = f_rec.get("model_view") or getattr(front_view, "ModelViewName", "Front")
        fu, fv = _view_axes_for_name(f_model, front_view)

        e_min_u, e_max_u = _select_extreme_edges_along_axis(all_edges, fu, fv)
        if e_min_u is not None and e_max_u is not None:
            off = next_offset(f_jid, "top")
            pos_len = [
                (f_bounds[0] + f_bounds[2]) * 0.5,
                f_bounds[3] + off,
                0.0,
            ]
            placed_overall.append(
                {
                    "role": "overall_length",
                    **_place_associative_edge_dimension(
                        ops,
                        work,
                        front_view,
                        e_min_u,
                        e_max_u,
                        "horizontal",
                        pos_len,
                        "MCP_OVERALL_LENGTH",
                    ),
                }
            )

        e_min_v, e_max_v = _select_extreme_edges_along_axis(all_edges, fv, fu)
        if e_min_v is not None and e_max_v is not None:
            off = next_offset(f_jid, "left")
            pos_h = [
                max(10.0, f_bounds[0] - off),
                (f_bounds[1] + f_bounds[3]) * 0.5,
                0.0,
            ]
            placed_overall.append(
                {
                    "role": "overall_height",
                    **_place_associative_edge_dimension(
                        ops,
                        work,
                        front_view,
                        e_min_v,
                        e_max_v,
                        "vertical",
                        pos_h,
                        "MCP_OVERALL_HEIGHT",
                    ),
                }
            )

        depth_view = top_view or side_view
        if depth_view is not None and depth_view is not front_view:
            d_jid = getattr(depth_view, "JournalIdentifier", "DEPTH")
            d_rec = state["view_records"].get(d_jid, {})
            d_bounds = d_rec.get("bounds") or _view_bounds_2d(ops, work, depth_view)
            d_model = d_rec.get("model_view") or getattr(depth_view, "ModelViewName", "Top")
            du, dv = _view_axes_for_name(d_model, depth_view)
            if depth_view is top_view:
                e_d0, e_d1 = _select_extreme_edges_along_axis(all_edges, dv, du)
                off = next_offset(d_jid, "left")
                pos_w = [
                    max(10.0, d_bounds[0] - off),
                    (d_bounds[1] + d_bounds[3]) * 0.5,
                    0.0,
                ]
                meas = "vertical"
            else:
                e_d0, e_d1 = _select_extreme_edges_along_axis(all_edges, du, dv)
                off = next_offset(d_jid, "top")
                pos_w = [
                    (d_bounds[0] + d_bounds[2]) * 0.5,
                    d_bounds[3] + off,
                    0.0,
                ]
                meas = "horizontal"
            if e_d0 is not None and e_d1 is not None:
                placed_overall.append(
                    {
                        "role": "overall_width",
                        **_place_associative_edge_dimension(
                            ops,
                            work,
                            depth_view,
                            e_d0,
                            e_d1,
                            meas,
                            pos_w,
                            "MCP_OVERALL_WIDTH",
                        ),
                    }
                )

    comp_edges_map = {}
    for comp_rec in geom["components"]:
        for key in (comp_rec["name"], comp_rec["display_name"], comp_rec["journal_id"]):
            if key and comp_rec["edges"]:
                comp_edges_map[str(key)] = comp_rec["edges"]

    for idx, fit_spec in enumerate(params.get("fit_dimensions") or [], start=1):
        if not isinstance(fit_spec, dict):
            raise ValueError("each fit_dimensions item must be an object")
        target_view = (
            ops._find_drafting_view(sheet, fit_spec.get("view_id"))
            if fit_spec.get("view_id")
            else front_view
        )
        v_jid = getattr(target_view, "JournalIdentifier", "FRONT")
        v_rec = state["view_records"].get(v_jid, {})
        v_bounds = v_rec.get("bounds") or _view_bounds_2d(ops, work, target_view)
        v_model = v_rec.get("model_view") or getattr(target_view, "ModelViewName", "Front")
        vu, vv = _view_axes_for_name(v_model, target_view)

        measurement = str(fit_spec.get("measurement", "horizontal")).strip().lower()
        dim_name = ops._safe_object_name(
            fit_spec.get("name"), "MCP_FIT_DIM_%02d" % idx
        )
        fit_tol = fit_spec.get("fit_tolerance") or fit_spec.get("appended_text")
        prefix = fit_spec.get("prefix")

        first_comp = fit_spec.get("first_component_id")
        second_comp = fit_spec.get("second_component_id")
        axis_vec = vu if measurement == "horizontal" else vv

        if first_comp and second_comp:
            edges_a = comp_edges_map.get(str(first_comp))
            edges_b = comp_edges_map.get(str(second_comp))
            if not edges_a or not edges_b:
                raise ValueError(
                    "fit_dimensions component edges not found for %s / %s"
                    % (first_comp, second_comp)
                )
            edge_a = edges_a[0]
            edge_b = next(
                (item for item in edges_b if int(item["tag"]) != int(edge_a["tag"])),
                edges_b[0],
            )
        elif first_comp and str(first_comp) in comp_edges_map:
            comp_pool = comp_edges_map[str(first_comp)]
            edge_a, edge_b = _select_extreme_edges_along_axis(comp_pool, axis_vec)
            if edge_a is None or edge_b is None:
                raise ValueError(
                    "component %s does not have two distinct edges for fit dimension"
                    % first_comp
                )
        elif fit_spec.get("first_edge_selector") and fit_spec.get("second_edge_selector"):
            r1 = ops._resolve_topology_object(
                work, fit_spec, "edge", fit_spec["first_edge_selector"]
            )
            r2 = ops._resolve_topology_object(
                work, fit_spec, "edge", fit_spec["second_edge_selector"]
            )
            edge_a = {"object": r1["object"], "midpoint": r1["record"]["midpoint"], "tag": r1["record"]["tag"]}
            edge_b = {"object": r2["object"], "midpoint": r2["record"]["midpoint"], "tag": r2["record"]["tag"]}
        else:
            edge_a, edge_b = _select_extreme_edges_along_axis(all_edges, axis_vec)

        if fit_spec.get("position") is not None:
            pos = ops._vector3("fit_dimensions.position", fit_spec.get("position"))
        elif measurement == "vertical":
            off = next_offset(v_jid, "right")
            pos = [v_bounds[2] + off, (v_bounds[1] + v_bounds[3]) * 0.5, 0.0]
        else:
            off = next_offset(v_jid, "bottom")
            pos = [(v_bounds[0] + v_bounds[2]) * 0.5, max(10.0, v_bounds[1] - off), 0.0]

        placed_fits.append(
            _place_associative_edge_dimension(
                ops,
                work,
                target_view,
                edge_a,
                edge_b,
                measurement,
                pos,
                dim_name,
                appended_text=fit_tol,
                prefix_text=prefix,
            )
        )

    work.DrawingSheets.RefreshCurrentSheet()
    return {
        "ok": True,
        "part": work.Leaf,
        "sheet_name": getattr(sheet, "Name", None),
        "overall_dimension_count": len(placed_overall),
        "overall_dimensions": placed_overall,
        "fit_dimension_count": len(placed_fits),
        "fit_dimensions": placed_fits,
        "total_sheet_dimension_count": len(list(work.Dimensions)),
    }


def op_inspect_drawing_sheet(ops, params):
    work = ops._work_part()
    sheet_id = params.get("sheet_id")
    sheet = None
    if sheet_id:
        token = str(sheet_id).strip()
        for candidate in list(getattr(work, "DrawingSheets", []) or []):
            if token in (
                getattr(candidate, "Name", ""),
                getattr(candidate, "JournalIdentifier", ""),
            ):
                sheet = candidate
                break
        if sheet is None:
            raise ValueError("sheet_id did not match any drawing sheet: %s" % token)
    else:
        sheet = ops._current_drawing_sheet(work)

    state = _sheet_state(work, sheet)
    views_out = []
    collision_boxes = []
    for view in list(sheet.GetDraftingViews()):
        jid = getattr(view, "JournalIdentifier", "")
        cached = state["view_records"].get(jid, {})
        bounds = cached.get("bounds") or _view_bounds_2d(ops, work, view)
        v_name = getattr(view, "Name", None) or cached.get("name") or jid
        views_out.append(
            {
                "name": v_name,
                "journal_id": jid,
                "kind": cached.get("kind", "drafting_view"),
                "model_view": cached.get("model_view") or getattr(view, "ModelViewName", None),
                "scale": float(cached.get("scale") or getattr(view, "Scale", 1.0) or 1.0),
                "explosion_name": cached.get("explosion_name"),
                "bounds": [round(float(v), 2) for v in bounds],
            }
        )
        collision_boxes.append(("view:%s" % v_name, bounds))

    if state["parts_list_bounds"] is not None:
        collision_boxes.append(("parts_list", state["parts_list_bounds"]))
    if state["title_block_bounds"] is not None:
        collision_boxes.append(("title_block", state["title_block_bounds"]))

    collision_audit = audit_sheet_collisions(collision_boxes, clearance_mm=0.5)
    annotations = ops._op_inspect_drawing_annotations({})

    id_symbols = []
    ann_mgr = getattr(work, "Annotations", None)
    for sym in list(getattr(ann_mgr, "IdSymbols", []) or []):
        id_symbols.append(
            {
                "name": getattr(sym, "Name", None),
                "journal_id": getattr(sym, "JournalIdentifier", None),
                "upper_text": getattr(sym, "UpperText", None),
                "lower_text": getattr(sym, "LowerText", None),
                "origin": ops._point_to_list(sym.AnnotationOrigin)
                if hasattr(sym, "AnnotationOrigin")
                else None,
            }
        )

    return {
        "ok": True,
        "part": work.Leaf,
        "sheet_name": getattr(sheet, "Name", None),
        "sheet_journal_id": getattr(sheet, "JournalIdentifier", None),
        "length_mm": float(sheet.Length),
        "height_mm": float(sheet.Height),
        "view_count": len(views_out),
        "views": views_out,
        "bom_item_count": len(state["bom_items"]),
        "bom_items": state["bom_items"],
        "balloon_count": max(len(id_symbols), len(state["balloons"])),
        "balloons": id_symbols or state["balloons"],
        "dimension_count": annotations["dimension_count"],
        "dimensions": annotations["dimensions"],
        "note_count": annotations["note_count"],
        "notes": annotations["notes"],
        "layout_audit": collision_audit,
    }


def op_export_drawing_pdf(ops, params):
    work = ops._work_part()
    sheet = ops._current_drawing_sheet(work)
    output_path = ops._workspace_exchange_path(
        params.get("file_name"), {".pdf"}, must_exist=False
    )
    overwrite = bool(params.get("overwrite", False))
    if os.path.exists(output_path) and not overwrite:
        raise IOError("PDF file already exists; set overwrite=true to replace it")

    requested_names = params.get("sheet_names")
    if requested_names:
        all_sheets = list(getattr(work, "DrawingSheets", [sheet]))
        sheets = [
            s
            for s in all_sheets
            if getattr(s, "Name", None) in requested_names
            or getattr(s, "JournalIdentifier", None) in requested_names
        ]
        if not sheets:
            raise ValueError("sheet_names did not match any drawing sheets")
    else:
        sheets = [sheet]

    plot_mgr = getattr(work, "PlotManager", None)
    create_pdf_builder = (
        getattr(plot_mgr, "CreatePrintPdfbuilder", None)
        or getattr(plot_mgr, "CreatePrintPdfBuilder", None)
    )
    if plot_mgr is None or not callable(create_pdf_builder):
        raise RuntimeError(
            "NX PlotManager.CreatePrintPdfbuilder / CreatePrintPdfBuilder is unavailable"
        )

    builder = create_pdf_builder()
    try:
        if hasattr(builder, "Scale"):
            builder.Scale = 1.0
        if hasattr(builder, "Action"):
            action_enum = getattr(getattr(ops.NXOpen, "PrintPDFBuilder", None), "ActionOption", None)
            if action_enum is not None and hasattr(action_enum, "Native"):
                builder.Action = action_enum.Native
        if hasattr(builder, "SourceBuilder") and hasattr(builder.SourceBuilder, "SetSheets"):
            builder.SourceBuilder.SetSheets(sheets)
        builder.Filename = output_path
        if hasattr(builder, "Assign"):
            builder.Assign()
        builder.Commit()
    finally:
        builder.Destroy()

    if not os.path.isfile(output_path) or os.path.getsize(output_path) <= 0:
        raise RuntimeError("NX did not create a non-empty PDF file at %s" % output_path)
    with open(output_path, "rb") as handle:
        header = handle.read(8)
    return {
        "ok": True,
        "part": work.Leaf,
        "output_file": output_path,
        "file_size": os.path.getsize(output_path),
        "sheet_names": [getattr(s, "Name", None) for s in sheets],
        "pdf_header_valid": header.startswith(b"%PDF"),
    }


def op_generate_assembly_engineering_drawing(ops, params):
    """End-to-end orchestrator for Complex Assembly Engineering Drawings in Siemens NX."""
    work = ops._work_part()
    sheet_name = ops._safe_object_name(
        params.get("sheet_name"), "MCP_ASSEMBLY_DRAWING"
    )
    projection = str(params.get("projection", "first")).strip().lower()
    include_ortho = bool(params.get("include_orthographic", True))
    include_iso = bool(params.get("include_isometric", False))
    include_exploded = bool(params.get("include_exploded_view", True))
    include_section = bool(params.get("include_section_view", False))
    include_detail = bool(params.get("include_detail_view", False))
    include_bom = bool(params.get("include_parts_list", True))
    include_balloons = bool(params.get("include_auto_balloons", True))
    include_overall_dims = bool(params.get("include_overall_dimensions", True))
    bom_scope = str(params.get("bom_scope", "top_level")).strip().lower()

    assembled_geom = collect_assembly_drawing_geometry(ops, work, explosion=None)
    is_assembly = assembled_geom["is_assembly"]
    if not is_assembly:
        include_exploded = False

    explosion_obj = None
    explosion_report = None
    exp_name = ops._safe_object_name(
        params.get("explosion_name"), "MCP_EXPLODED_VIEW"
    )
    if include_exploded:
        explosion_obj = ops._find_static_explosion(work, exp_name)
        if explosion_obj is None or params.get("explosion_moves") is not None:
            explosion_report = ops._op_create_exploded_view(
                {
                    "name": exp_name,
                    "moves": params.get("explosion_moves"),
                    "component_ids": params.get("explosion_component_ids"),
                    "auto_distance": params.get("explosion_auto_distance"),
                    "replace_existing": True,
                    "show": False,
                    "save": False,
                }
            )
            explosion_obj = ops._find_static_explosion(work, exp_name)

    exploded_geom = (
        collect_assembly_drawing_geometry(ops, work, explosion=explosion_obj)
        if explosion_obj is not None
        else assembled_geom
    )
    bom_preview = extract_assembly_bom_items(ops, work, scope=bom_scope)

    raw_scale = params.get("scale")
    requested_scale = (
        None
        if raw_scale is None or str(raw_scale).strip().lower() == "auto"
        else float(raw_scale)
    )
    det_spec_preview = dict(params.get("detail_spec") or {})
    plan = compute_assembly_drawing_layout(
        assembled_geom["bbox"],
        exploded_bbox=exploded_geom["bbox"],
        bom_row_count=len(bom_preview),
        requested_size=params.get("size", "auto"),
        requested_scale=requested_scale,
        projection=projection,
        include_orthographic=include_ortho,
        include_isometric=include_iso,
        include_exploded=include_exploded,
        include_section=include_section,
        include_detail=include_detail,
        detail_radius_mm=float(det_spec_preview.get("radius_mm", 15.0)),
    )

    sheet_res = ops._op_create_drawing_sheet(
        {
            "name": sheet_name,
            "size": plan["size"],
            "scale_numerator": plan["scale_numerator"],
            "scale_denominator": plan["scale_denominator"],
            "projection": plan["projection"],
            "create_base_view": False,
        }
    )
    sheet = ops._current_drawing_sheet(work)
    try:
        sheet.Scale = plan["scale"]
    except Exception:
        pass
    state = _sheet_state(work, sheet)
    state["title_block_bounds"] = plan["title_block_bounds"]

    created_views = {}
    if include_ortho:
        front_spec = plan["views"]["front"]
        front_res = op_create_base_drawing_view(
            ops,
            {
                "model_view": "Front",
                "view_position": front_spec["position"],
                "scale": front_spec["scale"],
                "view_name": "%s_FRONT" % sheet_name,
            },
        )
        created_views["front"] = front_res

        top_spec = plan["views"]["top"]
        top_proj = ops._op_create_projected_view(
            {
                "parent_view_id": front_res["view_journal_id"],
                "view_position": top_spec["position"],
                "view_name": "%s_TOP" % sheet_name,
            }
        )
        state["view_records"][top_proj["view_journal_id"]] = {
            "name": top_proj["view_name"],
            "journal_id": top_proj["view_journal_id"],
            "kind": "projected",
            "model_view": "Top",
            "scale": top_spec["scale"],
            "position": top_spec["position"],
            "bounds": [
                top_spec["position"][0] - top_spec["size_2d"][0] * 0.5,
                top_spec["position"][1] - top_spec["size_2d"][1] * 0.5,
                top_spec["position"][0] + top_spec["size_2d"][0] * 0.5,
                top_spec["position"][1] + top_spec["size_2d"][1] * 0.5,
            ],
        }
        created_views["top"] = top_proj

        side_spec = plan["views"]["side"]
        side_proj = ops._op_create_projected_view(
            {
                "parent_view_id": front_res["view_journal_id"],
                "view_position": side_spec["position"],
                "view_name": "%s_SIDE" % sheet_name,
            }
        )
        state["view_records"][side_proj["view_journal_id"]] = {
            "name": side_proj["view_name"],
            "journal_id": side_proj["view_journal_id"],
            "kind": "projected",
            "model_view": side_spec["model_view"],
            "scale": side_spec["scale"],
            "position": side_spec["position"],
            "bounds": [
                side_spec["position"][0] - side_spec["size_2d"][0] * 0.5,
                side_spec["position"][1] - side_spec["size_2d"][1] * 0.5,
                side_spec["position"][0] + side_spec["size_2d"][0] * 0.5,
                side_spec["position"][1] + side_spec["size_2d"][1] * 0.5,
            ],
        }
        created_views["side"] = side_proj

    if include_section and "front" in created_views and "section" in plan["views"]:
        sec_cfg = dict(params.get("section_spec") or {})
        created_views["section"] = op_create_section_drawing_view(
            ops,
            {
                "parent_view_id": created_views["front"]["view_journal_id"],
                "view_position": plan["views"]["section"]["position"],
                "orientation": sec_cfg.get("orientation", "vertical"),
                "cut_offset_mm": sec_cfg.get("cut_offset_mm", 0.0),
                "section_label": sec_cfg.get("section_label", "A"),
                "view_name": "%s_SECTION_A_A" % sheet_name,
            },
        )

    if include_detail and "front" in created_views and "detail" in plan["views"]:
        det_cfg = dict(params.get("detail_spec") or {})
        created_views["detail"] = op_create_detail_drawing_view(
            ops,
            {
                "parent_view_id": created_views["front"]["view_journal_id"],
                "center_position": det_cfg.get("center_position"),
                "radius_mm": det_cfg.get("radius_mm", 15.0),
                "scale": det_cfg.get("scale", plan["views"]["detail"]["scale"]),
                "view_position": plan["views"]["detail"]["position"],
                "detail_label": det_cfg.get("detail_label", "B"),
                "view_name": "%s_DETAIL_B" % sheet_name,
            },
        )

    if include_iso and "isometric" in plan["views"]:
        iso_spec = plan["views"]["isometric"]
        created_views["isometric"] = op_create_base_drawing_view(
            ops,
            {
                "model_view": "Isometric",
                "view_position": iso_spec["position"],
                "scale": iso_spec["scale"],
                "view_name": "%s_ISO" % sheet_name,
            },
        )

    if include_exploded and "exploded" in plan["views"]:
        exp_spec = plan["views"]["exploded"]
        created_views["exploded"] = op_place_exploded_drawing_view(
            ops,
            {
                "explosion_name": exp_name,
                "model_view": "Isometric",
                "view_position": exp_spec["position"],
                "scale": exp_spec["scale"],
                "view_name": "%s_EXPLODED_ISO" % sheet_name,
                "create_if_missing": False,
                "hide_in_other_views": True,
            },
        )

    # Title block note
    tb_fields = dict(params.get("title_block") or {})
    tb_Bounds = plan["title_block_bounds"]
    tb_lines = [
        "TITLE: %s" % tb_fields.get("title", work.Leaf),
        "DWG NO: %s   SCALE: %s:%s   SHEET: %s (%s-ANGLE)"
        % (
            tb_fields.get("drawing_no", work.Leaf),
            int(plan["scale_numerator"]) if plan["scale_numerator"].is_integer() else plan["scale_numerator"],
            int(plan["scale_denominator"]) if plan["scale_denominator"].is_integer() else plan["scale_denominator"],
            plan["size"],
            plan["projection"].upper(),
        ),
        "DESIGNER: %s   UNITS: mm" % tb_fields.get("designer", "EngiAxis NX MCP"),
    ]
    title_note = ops._op_create_drafting_note(
        {
            "lines": tb_lines,
            "position": [tb_Bounds[0] + 4.0, tb_Bounds[3] - 4.0, 0.0],
            "note_name": "%s_TITLE_BLOCK" % sheet_name,
        }
    )

    tech_notes_res = None
    tech_lines = params.get("technical_notes")
    if tech_lines:
        tech_notes_res = ops._op_create_drafting_note(
            {
                "lines": tech_lines,
                "position": plan["technical_notes_position"],
                "note_name": "%s_TECH_NOTES" % sheet_name,
            }
        )

    parts_list_res = None
    if include_bom:
        pl_bounds = plan["parts_list_bounds"]
        parts_list_res = op_create_drawing_parts_list(
            ops,
            {
                "scope": bom_scope,
                "direction": "up",
                "position": [pl_bounds[0], pl_bounds[3], 0.0],
                "table_name": "%s_PARTS_LIST" % sheet_name,
            },
        )

    balloons_res = None
    if include_balloons and is_assembly:
        balloon_view_key = (
            "exploded"
            if "exploded" in created_views
            else ("isometric" if "isometric" in created_views else "front")
        )
        if balloon_view_key in created_views:
            balloons_res = op_create_drawing_auto_balloons(
                ops,
                {
                    "view_id": created_views[balloon_view_key]["view_journal_id"],
                    "explosion_name": exp_name if balloon_view_key == "exploded" else None,
                    "balloon_size": params.get("balloon_size", 8.0),
                    "include_quantity": bool(params.get("balloon_include_quantity", False)),
                },
            )

    dimensions_res = None
    fit_dims = params.get("fit_dimensions") or []
    if (include_overall_dims or fit_dims) and "front" in created_views and len(assembled_geom["edges"]) >= 2:
        dimensions_res = op_create_assembly_drawing_dimensions(
            ops,
            {
                "include_overall": include_overall_dims,
                "front_view_id": created_views["front"]["view_journal_id"],
                "top_view_id": created_views.get("top", {}).get("view_journal_id"),
                "side_view_id": created_views.get("side", {}).get("view_journal_id"),
                "fit_dimensions": fit_dims,
            },
        )

    inspection = op_inspect_drawing_sheet(ops, {"sheet_id": sheet_res["sheet_journal_id"]})

    pdf_res = None
    pdf_file = params.get("export_pdf_file")
    if pdf_file:
        pdf_res = op_export_drawing_pdf(
            ops,
            {
                "file_name": pdf_file,
                "sheet_names": [sheet_res["sheet_name"]],
                "overwrite": bool(params.get("overwrite", False)),
            },
        )

    return {
        "ok": True,
        "part": work.Leaf,
        "is_assembly": is_assembly,
        "sheet": sheet_res,
        "layout_plan": plan,
        "explosion": explosion_report,
        "views": created_views,
        "title_block": title_note,
        "technical_notes": tech_notes_res,
        "parts_list": parts_list_res,
        "auto_balloons": balloons_res,
        "dimensions": dimensions_res,
        "inspection": inspection,
        "pdf_export": pdf_res,
    }
