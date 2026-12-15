"""Native SolidWorks engineering drawing (.SLDDRW) automation, layout, and annotations."""

from __future__ import annotations

import datetime
import math
import os
from pathlib import Path
from typing import Any

from .contracts import ContractError, require_finite, require_positive, require_text
from .file_safety import protected_output
from .inspection import get_bounding_box, get_mass_properties
from .metadata import get_material, set_custom_properties
from .native_features import _cast_to, _com_value, _empty_callout, rebuild
from .safety import SafetyError

MM = 0.001
_DOC_PART = 1
_DOC_ASSEMBLY = 2
_DOC_DRAWING = 3

# SolidWorks paper sizes (width_mm, height_mm, swDwgPaperSizes_e, swDwgTemplates_e, template candidates)
PAPER_PRESETS: dict[str, dict[str, Any]] = {
    "A0": {
        "width_mm": 1189.0,
        "height_mm": 841.0,
        "paper_size_enum": 11,
        "template_enum": 11,
        "template_names": ("gb_a0.drwdot", "a0.drwdot", "Drawing.drwdot"),
        "sheetformat_names": ("a0 - gb.slddrt", "a0 - iso.slddrt", "a0 - landscape.slddrt"),
        "title_block_mm": (180.0, 56.0),
        "margins_mm": (25.0, 10.0, 10.0, 10.0),  # left, right, top, bottom
    },
    "A1": {
        "width_mm": 841.0,
        "height_mm": 594.0,
        "paper_size_enum": 10,
        "template_enum": 10,
        "template_names": ("gb_a1.drwdot", "a1.drwdot", "Drawing.drwdot"),
        "sheetformat_names": ("a1 - gb.slddrt", "a1 - iso.slddrt", "a1 - landscape.slddrt"),
        "title_block_mm": (180.0, 56.0),
        "margins_mm": (25.0, 10.0, 10.0, 10.0),
    },
    "A2": {
        "width_mm": 594.0,
        "height_mm": 420.0,
        "paper_size_enum": 9,
        "template_enum": 9,
        "template_names": ("gb_a2.drwdot", "a2.drwdot", "Drawing.drwdot"),
        "sheetformat_names": ("a2 - gb.slddrt", "a2 - iso.slddrt", "a2 - landscape.slddrt"),
        "title_block_mm": (180.0, 56.0),
        "margins_mm": (25.0, 10.0, 10.0, 10.0),
    },
    "A3": {
        "width_mm": 420.0,
        "height_mm": 297.0,
        "paper_size_enum": 8,
        "template_enum": 8,
        "template_names": ("gb_a3.drwdot", "a3.drwdot", "Drawing.drwdot"),
        "sheetformat_names": ("a3 - gb.slddrt", "a3 - iso.slddrt", "a3 - landscape.slddrt"),
        "title_block_mm": (180.0, 56.0),
        "margins_mm": (25.0, 5.0, 5.0, 5.0),
    },
    "A4": {
        "width_mm": 297.0,
        "height_mm": 210.0,
        "paper_size_enum": 6,
        "template_enum": 6,
        "template_names": ("gb_a4.drwdot", "a4.drwdot", "Drawing.drwdot"),
        "sheetformat_names": ("a4 - gb.slddrt", "a4 - iso.slddrt", "a4 - landscape.slddrt"),
        "title_block_mm": (140.0, 48.0),
        "margins_mm": (25.0, 5.0, 5.0, 5.0),
    },
    "A4P": {
        "width_mm": 210.0,
        "height_mm": 297.0,
        "paper_size_enum": 7,
        "template_enum": 7,
        "template_names": ("gb_a4p.drwdot", "a4p.drwdot", "Drawing.drwdot"),
        "sheetformat_names": ("a4 - portrait.slddrt", "a4 - gb.slddrt"),
        "title_block_mm": (180.0, 56.0),
        "margins_mm": (25.0, 5.0, 5.0, 5.0),
    },
}

# GB/T 14690 / ISO 5455 preferred engineering drawing scales (largest to smallest)
STANDARD_SCALES: list[tuple[float, float]] = [
    (20.0, 1.0),
    (10.0, 1.0),
    (5.0, 1.0),
    (4.0, 1.0),
    (2.5, 1.0),
    (2.0, 1.0),
    (1.0, 1.0),
    (1.0, 1.5),
    (1.0, 2.0),
    (1.0, 2.5),
    (1.0, 4.0),
    (1.0, 5.0),
    (1.0, 10.0),
    (1.0, 15.0),
    (1.0, 20.0),
    (1.0, 25.0),
    (1.0, 50.0),
    (1.0, 100.0),
    (1.0, 200.0),
    (1.0, 500.0),
]

# View name mapping: canonical name -> candidate SolidWorks API orientation strings
STANDARD_VIEW_CANDIDATES: dict[str, tuple[str, ...]] = {
    "front": ("*Front", "*前视"),
    "back": ("*Back", "*后视"),
    "top": ("*Top", "*上视"),
    "bottom": ("*Bottom", "*下视"),
    "left": ("*Left", "*左视"),
    "right": ("*Right", "*右视"),
    "isometric": ("*Isometric", "*等轴测"),
    "trimetric": ("*Trimetric", "*三轴测"),
    "dimetric": ("*Dimetric", "*二轴测"),
    "current": ("*Current", "*当前"),
}

DISPLAY_MODES: dict[str, int] = {
    "wireframe": 0,  # swWIREFRAME
    "hidden_lines_visible": 1,  # swHIDDEN_GREYED
    "hidden_lines_removed": 2,  # swHIDDEN
    "shaded": 3,  # swSHADED
    "shaded_with_edges": 7,  # swSHADED_EDGES
    "default": 8,  # swDisplayModeDEFAULT
}
DISPLAY_MODE_NAMES = {code: name for name, code in DISPLAY_MODES.items()}

TANGENT_EDGE_MODES: dict[str, int] = {
    "removed": 0,  # swTangentEdgesHidden
    "phantom": 1,  # swTangentEdgesVisibleAndFonted
    "visible": 2,  # swTangentEdgesVisible
}
TANGENT_EDGE_NAMES = {code: name for name, code in TANGENT_EDGE_MODES.items()}

VIEW_TYPE_NAMES: dict[int, str] = {
    1: "sheet",
    2: "section",
    3: "detail",
    4: "projected",
    5: "auxiliary",
    6: "standard",
    7: "named",
    8: "relative",
    9: "detached",
    10: "alternate_position",
}

BOM_TYPES: dict[str, int] = {
    "parts_only": 1,  # swBomType_PartsOnly
    "top_level_only": 2,  # swBomType_TopLevelOnly
    "indented": 3,  # swBomType_Indented
    "flattened": 4,  # swBomType_Flattened
}

ANCHOR_TYPES: dict[str, int] = {
    "top_left": 1,  # swBOMConfigurationAnchor_TopLeft
    "top_right": 2,  # swBOMConfigurationAnchor_TopRight
    "bottom_left": 3,  # swBOMConfigurationAnchor_BottomLeft
    "bottom_right": 4,  # swBOMConfigurationAnchor_BottomRight
}

BALLOON_LAYOUTS: dict[str, int] = {
    "square": 1,
    "circular": 2,
    "top": 3,
    "bottom": 4,
    "right": 5,
    "left": 6,
}

BALLOON_STYLES: dict[str, int] = {
    "none": 0,
    "circular": 1,
    "triangle": 2,
    "hexagon": 3,
    "box": 4,
    "diamond": 5,
    "pentagon": 6,
    "split_circle": 7,
    "underline": 10,
    "square": 11,
}

TOLERANCE_TYPES: dict[str, int] = {
    "none": 0,
    "basic": 1,
    "bilateral": 2,
    "limit": 3,
    "symmetric": 4,
    "min": 5,
    "max": 6,
    "fit": 7,
    "fit_with_tolerance": 8,
    "fit_tolerance_only": 9,
}

SURFACE_FINISH_TYPES: dict[str, int] = {
    "basic": 0,  # swSFBasic
    "machining_required": 1,  # swSFMachining_Req
    "no_machining": 2,  # swSFDont_Machine
}

SURFACE_LAY_SYMBOLS: dict[str, int] = {
    "none": 0,
    "circular": 1,
    "crossed": 2,
    "multidirectional": 3,
    "parallel": 4,
    "perpendicular": 5,
    "radial": 6,
    "particulate": 7,
}

# SolidWorks IGtol geometric characteristic tags used by SetFrameSymbols2
GDT_SYMBOLS: dict[str, str] = {
    "straightness": "<IGTOL-STR>",
    "flatness": "<IGTOL-FLAT>",
    "roundness": "<IGTOL-CIRC>",
    "circularity": "<IGTOL-CIRC>",
    "cylindricity": "<IGTOL-CYL>",
    "profile_line": "<IGTOL-LPROF>",
    "profile_surface": "<IGTOL-SPROF>",
    "angularity": "<IGTOL-ANG>",
    "perpendicularity": "<IGTOL-PERP>",
    "parallelism": "<IGTOL-PARA>",
    "position": "<IGTOL-POSI>",
    "concentricity": "<IGTOL-CONC>",
    "symmetry": "<IGTOL-SYMM>",
    "runout": "<IGTOL-RNOUT>",
    "total_runout": "<IGTOL-TRNOUT>",
}

GDT_MATERIAL_CONDITIONS: dict[str, str] = {
    "": "",
    "none": "",
    "M": "<MOD-MMC>",
    "MMC": "<MOD-MMC>",
    "L": "<MOD-LMC>",
    "LMC": "<MOD-LMC>",
    "S": "<MOD-RFS>",
    "RFS": "<MOD-RFS>",
}

TECHNICAL_NOTE_PRESETS: dict[str, list[str]] = {
    "machining": [
        "技术要求：",
        "1. 未注尺寸公差按 GB/T 1804-m 执行；",
        "2. 未注形位公差按 GB/T 1184-K 执行；",
        "3. 锐边倒钝 C0.5，去除加工毛刺及飞边；",
        "4. 未注表面粗糙度 Ra 3.2。",
    ],
    "sheet_metal": [
        "技术要求：",
        "1. 未注尺寸公差按 GB/T 1804-c 执行；",
        "2. 折弯内圆角按板厚标准执行，展开尺寸经折弯扣除核准；",
        "3. 剪切及冲裁边缘去毛刺、飞边；",
        "4. 表面清理油污后按规定进行表面处理。",
    ],
    "assembly": [
        "装配技术要求：",
        "1. 装配前所有零件须清洗干净，去除毛刺、铁屑及油污；",
        "2. 配合面及运动副装配时涂覆适量润滑脂；",
        "3. 各紧固件按规定力矩均匀拧紧，不得松动；",
        "4. 装配完成后各运动部件动作灵活，无卡滞、无异常干涉。",
    ],
    "casting": [
        "技术要求：",
        "1. 铸件尺寸公差按 GB/T 6414-CT8 执行；",
        "2. 未注铸造圆角 R3~R5，拔模斜度按工艺要求；",
        "3. 铸件不得有裂纹、缩孔、气孔、夹渣等影响强度的缺陷；",
        "4. 铸件经时效处理消除内应力，非加工面清理毛刺飞边。",
    ],
}


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _safe_empty_callout() -> Any:
    try:
        return _empty_callout()
    except ImportError:
        return None


def _double_array_variant(values: list[float]) -> Any:
    """Wrap numeric arrays as SAFEARRAY(VT_R8) for SolidWorks COM setters, with tuple fallback for mocks."""
    try:
        import pythoncom  # type: ignore
        from win32com.client import VARIANT  # type: ignore

        return VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, [float(v) for v in values])
    except ImportError:
        return tuple(float(v) for v in values)


def _empty_dispatch_array() -> Any:
    try:
        import pythoncom  # type: ignore
        from win32com.client import VARIANT  # type: ignore

        return VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_DISPATCH, [])
    except ImportError:
        return None


def _select_data(model: Any) -> Any:
    """Obtain an ISelectData instance for Entity.Select4 / Annotation.Select3 on live COM."""
    try:
        mgr = getattr(model, "SelectionManager", None)
        if mgr is not None:
            return _com_value(mgr, "CreateSelectData")
    except Exception:
        pass
    return None


def _set_view_position(view: Any, x_m: float, y_m: float) -> None:
    if hasattr(view, "_oleobj_"):
        view.Position = _double_array_variant([x_m, y_m])
    else:
        view.Position = (float(x_m), float(y_m))


def _set_view_scale_ratio(view: Any, num: float, den: float) -> None:
    if hasattr(view, "_oleobj_"):
        view.ScaleRatio = _double_array_variant([num, den])
    else:
        view.ScaleRatio = (float(num), float(den))


def _require_drawing(model: Any) -> Any:
    if model is None:
        raise ContractError("No active SolidWorks document")
    kind = int(_com_value(model, "GetType"))
    if kind != _DOC_DRAWING:
        raise ContractError("The active SolidWorks document must be a drawing (.SLDDRW)")
    return model


def _drawing_doc(model: Any) -> Any:
    """Return an object supporting IDrawingDoc methods on both mocks and live COM."""
    if hasattr(model, "GetCurrentSheet") and hasattr(model, "CreateDrawViewFromModelView3"):
        return model
    try:
        return _cast_to(model, "DrawingDoc")
    except Exception:
        return model


def _validate_point_2d(value: Any, name: str) -> tuple[float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ContractError(f"{name} must be a 2-element list [x_mm, y_mm]")
    return require_finite(value[0], f"{name}[0]"), require_finite(value[1], f"{name}[1]")


def _normalize_paper_size(paper_size: str) -> str:
    key = require_text(paper_size, "paper_size").upper().replace("-", "").replace("_", "")
    if key in {"A4PORTRAIT", "A4V", "A4VERTICAL"}:
        key = "A4P"
    if key == "CUSTOM":
        return "CUSTOM"
    if key not in PAPER_PRESETS:
        raise ContractError(
            f"Unsupported paper_size '{paper_size}'. Supported: {', '.join(sorted(PAPER_PRESETS))}, CUSTOM"
        )
    return key


def _normalize_projection(projection: str) -> bool:
    key = require_text(projection, "projection").lower().strip()
    if key in {"first_angle", "first", "gb", "iso"}:
        return True
    if key in {"third_angle", "third", "ansi", "asme"}:
        return False
    raise ContractError("projection must be 'first_angle' (GB/ISO) or 'third_angle' (ANSI)")


def _search_roots(settings: Any | None = None, app: Any | None = None) -> list[Path]:
    roots: list[Path] = []
    if settings is not None:
        for attr in ("drawing_template", "part_template", "assembly_template", "bom_template"):
            candidate = getattr(settings, attr, None)
            if candidate:
                parent = Path(candidate).parent
                if parent.exists() and parent not in roots:
                    roots.append(parent)
                if parent.parent.exists() and parent.parent not in roots:
                    roots.append(parent.parent)
    if app is not None:
        try:
            exe_dir = Path(str(_com_value(app, "GetExecutablePath")))
            if exe_dir.exists() and exe_dir not in roots:
                roots.append(exe_dir)
        except Exception:
            pass
    program_data = Path(os.getenv("ProgramData", "C:/ProgramData")) / "SOLIDWORKS"
    if program_data.exists():
        for child in sorted(program_data.glob("SOLIDWORKS *"), reverse=True):
            if child.is_dir() and child not in roots:
                roots.append(child)
    for drive in ("C:", "D:", "E:", "G:"):
        sw_dir = Path(f"{drive}/Program Files/SOLIDWORKS Corp/SOLIDWORKS")
        if sw_dir.exists() and sw_dir not in roots:
            roots.append(sw_dir)
    return roots


def list_drawing_templates(settings: Any | None = None, app: Any | None = None) -> dict[str, Any]:
    """Discover local SolidWorks drawing templates (.drwdot), sheet formats (.slddrt), and BOM templates."""
    roots = _search_roots(settings, app)
    drawing_templates: list[str] = []
    sheet_formats: list[str] = []
    bom_templates: list[str] = []
    seen_drw: set[str] = set()
    seen_fmt: set[str] = set()
    seen_bom: set[str] = set()

    for root in roots:
        for sub in (root, root / "templates", root / "lang" / "chinese-simplified", root / "lang" / "english", root / "lang" / "chinese-simplified" / "sheetformat", root / "lang" / "english" / "sheetformat"):
            if not sub.is_dir():
                continue
            for item in sorted(sub.iterdir()):
                if not item.is_file():
                    continue
                suffix = item.suffix.lower()
                norm = os.path.normcase(str(item))
                if suffix == ".drwdot" and norm not in seen_drw:
                    seen_drw.add(norm)
                    drawing_templates.append(str(item))
                elif suffix == ".slddrt" and norm not in seen_fmt:
                    seen_fmt.add(norm)
                    sheet_formats.append(str(item))
                elif suffix == ".sldbomtbt" and norm not in seen_bom:
                    seen_bom.add(norm)
                    bom_templates.append(str(item))

    default_by_paper: dict[str, str] = {}
    for paper_key, spec in PAPER_PRESETS.items():
        for candidate_name in spec["template_names"]:
            for path_str in drawing_templates:
                if Path(path_str).name.lower() == candidate_name.lower():
                    default_by_paper[paper_key] = path_str
                    break
            if paper_key in default_by_paper:
                break

    default_bom = None
    for preferred in ("gb-bom-material.sldbomtbt", "bom-standard.sldbomtbt", "bom-all.sldbomtbt"):
        for path_str in bom_templates:
            if Path(path_str).name.lower() == preferred:
                default_bom = path_str
                break
        if default_bom:
            break
    if default_bom is None and bom_templates:
        default_bom = bom_templates[0]

    return {
        "ok": True,
        "drawing_templates": drawing_templates,
        "sheet_formats": sheet_formats,
        "bom_templates": bom_templates,
        "default_by_paper_size": default_by_paper,
        "default_bom_template": default_bom,
    }


def resolve_drawing_template(
    paper_size: str = "A3",
    template_path: str | None = None,
    settings: Any | None = None,
    app: Any | None = None,
) -> Path:
    if template_path:
        path = Path(require_text(template_path, "template_path")).expanduser().resolve()
        if not path.is_file():
            raise ContractError(f"SolidWorks drawing template does not exist: {path}")
        return path

    paper_key = _normalize_paper_size(paper_size)
    catalog = list_drawing_templates(settings, app)
    if paper_key in catalog["default_by_paper_size"]:
        return Path(catalog["default_by_paper_size"][paper_key])

    configured = getattr(settings, "drawing_template", None)
    if configured and Path(configured).is_file():
        return Path(configured)

    if catalog["drawing_templates"]:
        return Path(catalog["drawing_templates"][0])

    raise ContractError(
        "No SolidWorks drawing template (.drwdot) found. Set SOLIDWORKS_DRAWING_TEMPLATE or supply template_path."
    )


def resolve_bom_template(
    template_path: str | None = None,
    settings: Any | None = None,
    app: Any | None = None,
) -> str:
    if template_path:
        path = Path(require_text(template_path, "bom_template_path")).expanduser().resolve()
        if not path.is_file():
            raise ContractError(f"SolidWorks BOM template does not exist: {path}")
        return str(path)
    configured = getattr(settings, "bom_template", None)
    if configured and Path(configured).is_file():
        return str(configured)
    catalog = list_drawing_templates(settings, app)
    if catalog["default_bom_template"]:
        return str(catalog["default_bom_template"])
    return ""


# ---------------------------------------------------------------------------
# Engineering scale & sheet auto-layout math (pure functions, unit-testable)
# ---------------------------------------------------------------------------

def choose_paper_and_scale(
    bbox_size_mm: list[float],
    paper_size: str = "auto",
    *,
    include_section_view: bool = False,
    include_bom: bool = False,
) -> dict[str, Any]:
    """Select an optimal GB/ISO paper size and standard scale for a 3-view + iso layout."""
    if len(bbox_size_mm) != 3:
        raise ContractError("bbox_size_mm must contain 3 positive dimensions [dx, dy, dz]")
    dx, dy, dz = (max(float(v), 1.0) for v in bbox_size_mm)

    # Orthographic layout needs width ~ (dx + dz) [+ extra column if section] and height ~ (dy + dz)
    width_factor = 1.45 if include_section_view else 1.0
    ortho_w = (dx + dz) * width_factor
    ortho_h = dy + dz

    requested = paper_size.strip().upper()
    if requested == "AUTO":
        candidate_papers = ["A4", "A3", "A2", "A1", "A0"]
    else:
        candidate_papers = [_normalize_paper_size(requested)]
        if candidate_papers == ["CUSTOM"]:
            candidate_papers = ["A3"]

    best_choice: dict[str, Any] | None = None
    for pk in candidate_papers:
        spec = PAPER_PRESETS[pk]
        left_m, right_m, top_m, bottom_m = spec["margins_mm"]
        usable_w = spec["width_mm"] - left_m - right_m - (25.0 if include_bom else 10.0)
        usable_h = spec["height_mm"] - top_m - bottom_m - 15.0
        gap_mm = 32.0 if pk in {"A4", "A4P"} else 45.0
        avail_w = max(usable_w - 2.6 * gap_mm, 60.0)
        avail_h = max(usable_h - 2.6 * gap_mm, 50.0)

        # Pick the largest standard scale where views fit comfortably (~78% utilization ceiling)
        chosen_scale = STANDARD_SCALES[-1]
        for num, den in STANDARD_SCALES:
            ratio = num / den
            if ortho_w * ratio <= avail_w * 0.85 and ortho_h * ratio <= avail_h * 0.82:
                chosen_scale = (num, den)
                break

        ratio = chosen_scale[0] / chosen_scale[1]
        best_choice = {
            "paper_size": pk,
            "sheet_width_mm": spec["width_mm"],
            "sheet_height_mm": spec["height_mm"],
            "scale_numerator": chosen_scale[0],
            "scale_denominator": chosen_scale[1],
            "scale_decimal": ratio,
        }
        # In AUTO mode, accept the first compact sheet that gives scale >= 1:2 (or A3 for comfortable readability)
        if requested != "AUTO":
            break
        if pk == "A3" and ratio >= 0.2:
            break
        if pk == "A4" and 0.5 <= ratio <= 2.0 and not include_section_view and not include_bom:
            break
        if pk in {"A2", "A1"} and ratio >= 0.1:
            break

    assert best_choice is not None
    return best_choice


def compute_sheet_layout(
    sheet_width_mm: float,
    sheet_height_mm: float,
    *,
    first_angle: bool = True,
    paper_size: str = "A3",
    include_section_view: bool = False,
    include_bom: bool = False,
) -> dict[str, Any]:
    """Compute clean, non-overlapping target center coordinates (mm) for views, BOM, and notes."""
    preset = PAPER_PRESETS.get(paper_size.upper(), PAPER_PRESETS["A3"])
    left_m, right_m, top_m, bottom_m = preset["margins_mm"]
    tb_w, tb_h = preset["title_block_mm"]

    x_min = left_m + 10.0
    x_max = sheet_width_mm - right_m - 10.0
    y_min = bottom_m + 10.0
    y_max = sheet_height_mm - top_m - 10.0

    draw_w = max(x_max - x_min, 120.0)
    draw_h = max(y_max - y_min, 100.0)

    # Reserve right-side strip for Iso / BOM / Section without colliding with bottom-right title block
    if first_angle:
        # GB/ISO first-angle: Front=upper-left, Top=lower-left, Left=upper-middle/right
        front_x = x_min + draw_w * (0.24 if include_section_view else 0.27)
        front_y = y_min + draw_h * 0.68
        top_x = front_x
        top_y = y_min + draw_h * 0.28
        side_x = x_min + draw_w * (0.53 if include_section_view else 0.62)
        side_y = front_y
        section_x = x_min + draw_w * 0.80
        section_y = front_y
        # Isometric goes in lower-right above title block (or upper-right if no section & BOM is at bottom-right)
        if include_bom:
            # Place BOM anchored at top_right so lower-right above title block or middle-right stays clean
            bom_anchor = "top_right"
            bom_x = sheet_width_mm - right_m
            bom_y = sheet_height_mm - top_m
            iso_x = x_min + draw_w * 0.62
            iso_y = max(y_min + tb_h + 32.0, y_min + draw_h * 0.30)
        else:
            bom_anchor = "top_right"
            bom_x = sheet_width_mm - right_m
            bom_y = sheet_height_mm - top_m
            iso_x = x_min + draw_w * (0.60 if include_section_view else 0.78)
            iso_y = max(y_min + tb_h + 32.0, y_min + draw_h * 0.32)
    else:
        # ANSI third-angle: Front=lower-left, Top=upper-left, Right=lower-middle
        front_x = x_min + draw_w * (0.24 if include_section_view else 0.27)
        front_y = y_min + draw_h * 0.30
        top_x = front_x
        top_y = y_min + draw_h * 0.70
        side_x = x_min + draw_w * (0.54 if include_section_view else 0.62)
        side_y = front_y
        section_x = x_min + draw_w * 0.80
        section_y = front_y
        bom_anchor = "top_right"
        bom_x = sheet_width_mm - right_m
        bom_y = sheet_height_mm - top_m
        iso_x = x_min + draw_w * (0.62 if include_bom else 0.76)
        iso_y = y_min + draw_h * 0.70

    # Technical notes: bottom-left clear zone or lower-middle left of title block
    notes_x = x_min + 4.0
    notes_y = y_min + 44.0
    if sheet_width_mm - right_m - tb_w > x_min + 115.0:
        notes_x = x_min + 4.0
        notes_y = y_min + 36.0

    # Detail view safe default placement
    detail_x = x_min + draw_w * 0.45
    detail_y = max(y_min + tb_h + 24.0, y_min + draw_h * 0.32)

    return {
        "front_mm": [round(front_x, 2), round(front_y, 2)],
        "top_mm": [round(top_x, 2), round(top_y, 2)],
        "side_mm": [round(side_x, 2), round(side_y, 2)],
        "isometric_mm": [round(iso_x, 2), round(iso_y, 2)],
        "section_mm": [round(section_x, 2), round(section_y, 2)],
        "detail_mm": [round(detail_x, 2), round(detail_y, 2)],
        "notes_mm": [round(notes_x, 2), round(notes_y, 2)],
        "bom_anchor": bom_anchor,
        "bom_mm": [round(bom_x, 2), round(bom_y, 2)],
        "title_block_zone_mm": [
            round(sheet_width_mm - right_m - tb_w, 2),
            round(bottom_m, 2),
            round(sheet_width_mm - right_m, 2),
            round(bottom_m + tb_h, 2),
        ],
    }


# ---------------------------------------------------------------------------
# Sheet & View Inspection helpers
# ---------------------------------------------------------------------------

def _sheet_properties(sheet: Any) -> dict[str, Any]:
    name = str(_com_value(sheet, "GetName"))
    props = _as_list(_com_value(sheet, "GetProperties2"))
    # ISheet::GetProperties2 returns [paperSize, templateIn, scale1, scale2, firstAngle, width, height, sameCustomProp]
    paper_size_enum = int(props[0]) if len(props) > 0 else -1
    scale_num = float(props[2]) if len(props) > 2 else 1.0
    scale_den = float(props[3]) if len(props) > 3 else 1.0
    first_angle = bool(props[4]) if len(props) > 4 else True
    width_mm = float(props[5]) * 1000.0 if len(props) > 5 else 420.0
    height_mm = float(props[6]) * 1000.0 if len(props) > 6 else 297.0
    try:
        template_name = str(_com_value(sheet, "GetTemplateName"))
    except Exception:
        template_name = ""
    return {
        "name": name,
        "paper_size_enum": paper_size_enum,
        "width_mm": round(width_mm, 2),
        "height_mm": round(height_mm, 2),
        "scale_numerator": scale_num,
        "scale_denominator": scale_den,
        "scale_text": f"{scale_num:g}:{scale_den:g}",
        "projection": "first_angle" if first_angle else "third_angle",
        "first_angle": first_angle,
        "template_name": template_name,
    }


def _iter_sheet_views(drawing: Any) -> list[Any]:
    """Return all non-sheet IView objects on the active sheet."""
    views: list[Any] = []
    try:
        sheet = _com_value(drawing, "GetCurrentSheet")
        raw = _com_value(sheet, "GetViews")
        if raw:
            for item in _as_list(raw):
                if item is not None:
                    views.append(item)
            if views:
                return views
    except Exception:
        pass

    # Fallback: walk linked list starting from GetFirstView() (first is sheet itself)
    try:
        view = _com_value(drawing, "GetFirstView")
        seen: set[int] = set()
        first = True
        while view is not None:
            vid = id(view)
            if vid in seen:
                break
            seen.add(vid)
            if not first:
                views.append(view)
            first = False
            view = _com_value(view, "GetNextView")
    except Exception:
        pass
    return views


def _view_name(view: Any) -> str:
    for attr in ("GetName2", "Name"):
        try:
            val = _com_value(view, attr)
            if val:
                return str(val)
        except Exception:
            continue
    return ""


def _view_summary(view: Any) -> dict[str, Any]:
    name = _view_name(view)
    try:
        pos = _as_list(_com_value(view, "Position"))
        position_mm = [round(float(pos[0]) * 1000.0, 2), round(float(pos[1]) * 1000.0, 2)] if len(pos) >= 2 else None
    except Exception:
        position_mm = None
    try:
        out = _as_list(_com_value(view, "GetOutline"))
        outline_mm = [round(float(v) * 1000.0, 2) for v in out[:4]] if len(out) >= 4 else None
    except Exception:
        outline_mm = None
    try:
        sr = _as_list(_com_value(view, "ScaleRatio"))
        scale_ratio = [float(sr[0]), float(sr[1])] if len(sr) >= 2 else None
    except Exception:
        scale_ratio = None
    try:
        scale_decimal = float(_com_value(view, "ScaleDecimal"))
    except Exception:
        scale_decimal = None
    try:
        vtype = int(_com_value(view, "Type"))
    except Exception:
        vtype = -1
    try:
        disp = int(_com_value(view, "GetDisplayMode2"))
    except Exception:
        disp = -1
    try:
        ref_model = str(_com_value(view, "GetReferencedModelName"))
    except Exception:
        ref_model = ""
    try:
        ref_config = str(_com_value(view, "ReferencedConfiguration"))
    except Exception:
        ref_config = ""
    try:
        base_view = _com_value(view, "GetBaseView")
        base_view_name = _view_name(base_view) if base_view is not None else None
    except Exception:
        base_view_name = None

    counts: dict[str, int] = {}
    for key, method in (
        ("dimensions", "GetDisplayDimensionCount"),
        ("notes", "GetNoteCount"),
        ("centerlines", "GetCenterLineCount"),
        ("center_marks", "GetCenterMarkCount"),
        ("gdt", "GetGTolCount"),
        ("surface_finish", "GetSFSymbolCount"),
        ("datum_tags", "GetDatumTagCount"),
    ):
        try:
            counts[key] = int(_com_value(view, method))
        except Exception:
            counts[key] = 0

    return {
        "name": name,
        "view_type": VIEW_TYPE_NAMES.get(vtype, str(vtype)),
        "referenced_model": ref_model,
        "configuration": ref_config,
        "base_view": base_view_name,
        "position_mm": position_mm,
        "outline_mm": outline_mm,
        "scale_ratio": scale_ratio,
        "scale_decimal": round(scale_decimal, 6) if scale_decimal is not None else None,
        "display_mode": DISPLAY_MODE_NAMES.get(disp, str(disp)),
        "annotation_counts": counts,
    }


def _find_view(drawing: Any, view_name: str) -> Any:
    target = require_text(view_name, "view_name")
    views = _iter_sheet_views(drawing)
    for view in views:
        if _view_name(view) == target:
            return view
    available = [_view_name(v) for v in views]
    raise ContractError(
        f"Drawing view '{target}' not found on the active sheet. Available views: {', '.join(available) or '<none>'}"
    )


def _read_table_rows(table_ann: Any, max_rows: int = 200) -> dict[str, Any]:
    rows_count = int(_com_value(table_ann, "RowCount"))
    cols_count = int(_com_value(table_ann, "ColumnCount"))
    try:
        title = str(_com_value(table_ann, "Title"))
    except Exception:
        title = ""
    rows: list[list[str]] = []
    for r in range(min(rows_count, max_rows)):
        row_cells: list[str] = []
        for c in range(cols_count):
            cell = ""
            for method in ("DisplayedText", "Text"):
                try:
                    val = _com_value(table_ann, method, r, c)
                    if val is not None:
                        cell = str(val)
                        break
                except Exception:
                    continue
            row_cells.append(cell)
        rows.append(row_cells)
    return {
        "title": title,
        "row_count": rows_count,
        "column_count": cols_count,
        "rows": rows,
        "truncated": rows_count > max_rows,
    }


def inspect_drawing(
    model: Any,
    *,
    include_dimensions: bool = True,
    include_notes: bool = True,
    include_tables: bool = True,
) -> dict[str, Any]:
    """Read full structure of the active SolidWorks drawing document."""
    _require_drawing(model)
    drawing = _drawing_doc(model)

    sheet_names = [str(s) for s in _as_list(_com_value(drawing, "GetSheetNames"))]
    current_sheet = _com_value(drawing, "GetCurrentSheet")
    active_sheet_info = _sheet_properties(current_sheet) if current_sheet is not None else None
    active_sheet_name = active_sheet_info["name"] if active_sheet_info else ""

    views = _iter_sheet_views(drawing)
    view_items = [_view_summary(v) for v in views]

    dimensions_out: list[dict[str, Any]] = []
    notes_out: list[dict[str, Any]] = []
    tables_out: list[dict[str, Any]] = []

    # Collect sheet-level + view-level notes, dimensions, tables
    all_containers: list[tuple[str, Any]] = []
    try:
        sheet_view = _com_value(drawing, "GetFirstView")
        if sheet_view is not None:
            all_containers.append((active_sheet_name or "Sheet", sheet_view))
    except Exception:
        pass
    for view in views:
        all_containers.append((_view_name(view), view))

    for container_name, container in all_containers:
        if include_dimensions:
            try:
                dims = _as_list(_com_value(container, "GetDisplayDimensions"))
                for dd in dims:
                    if dd is None:
                        continue
                    try:
                        dim = _com_value(dd, "GetDimension2", 0)
                        dname = str(_com_value(dim, "FullName")) if dim is not None else ""
                        val_m = float(_com_value(dim, "SystemValue")) if dim is not None else None
                    except Exception:
                        dname, val_m = "", None
                    try:
                        prefix = str(_com_value(dd, "GetText", 1) or "")
                        suffix = str(_com_value(dd, "GetText", 2) or "")
                    except Exception:
                        prefix, suffix = "", ""
                    dimensions_out.append(
                        {
                            "view": container_name,
                            "name": dname,
                            "value_mm": round(val_m * 1000.0, 4) if val_m is not None else None,
                            "prefix": prefix,
                            "suffix": suffix,
                        }
                    )
            except Exception:
                pass
        if include_notes:
            try:
                notes = _as_list(_com_value(container, "GetNotes"))
                for note in notes:
                    if note is None:
                        continue
                    try:
                        txt = str(_com_value(note, "GetText") or "")
                    except Exception:
                        txt = ""
                    notes_out.append({"view": container_name, "text": txt})
            except Exception:
                pass
        if include_tables:
            try:
                tables = _as_list(_com_value(container, "GetTableAnnotations"))
                for tbl in tables:
                    if tbl is None:
                        continue
                    try:
                        tables_out.append({"view": container_name, **_read_table_rows(tbl)})
                    except Exception:
                        continue
            except Exception:
                pass

    return {
        "ok": True,
        "title": str(_com_value(model, "GetTitle")),
        "path": str(_com_value(model, "GetPathName")),
        "sheet_count": len(sheet_names),
        "sheet_names": sheet_names,
        "active_sheet": active_sheet_info,
        "view_count": len(view_items),
        "views": view_items,
        "dimension_count": len(dimensions_out),
        "dimensions": dimensions_out if include_dimensions else [],
        "note_count": len(notes_out),
        "notes": notes_out if include_notes else [],
        "table_count": len(tables_out),
        "tables": tables_out if include_tables else [],
    }


# ---------------------------------------------------------------------------
# Sheet setup & multi-sheet management
# ---------------------------------------------------------------------------

def _configure_sheet(
    drawing: Any,
    sheet_name: str,
    *,
    paper_size: str = "A3",
    scale_numerator: float = 1.0,
    scale_denominator: float = 1.0,
    projection: str = "first_angle",
    custom_width_mm: float | None = None,
    custom_height_mm: float | None = None,
    template_name: str | None = None,
) -> dict[str, Any]:
    paper_key = _normalize_paper_size(paper_size)
    scale_num = require_positive(scale_numerator, "scale_numerator")
    scale_den = require_positive(scale_denominator, "scale_denominator")
    first_angle = _normalize_projection(projection)

    if paper_key == "CUSTOM":
        w_mm = require_positive(custom_width_mm, "custom_width_mm")
        h_mm = require_positive(custom_height_mm, "custom_height_mm")
        paper_enum = 12
        templ_enum = 12
    else:
        spec = PAPER_PRESETS[paper_key]
        w_mm = float(spec["width_mm"])
        h_mm = float(spec["height_mm"])
        paper_enum = int(spec["paper_size_enum"])
        templ_enum = int(spec["template_enum"])

    current_sheet = _com_value(drawing, "GetCurrentSheet")
    current_template = template_name
    if current_template is None and current_sheet is not None:
        try:
            current_template = str(_com_value(current_sheet, "GetTemplateName") or "")
        except Exception:
            current_template = ""
    current_template = current_template or ""
    if current_template:
        templ_enum = 12  # swDwgTemplateCustom when passing an explicit .slddrt template path

    ok = bool(
        _com_value(
            drawing,
            "SetupSheet5",
            sheet_name,
            paper_enum,
            templ_enum,
            scale_num,
            scale_den,
            first_angle,
            current_template,
            w_mm * MM,
            h_mm * MM,
            "Default",
            False,
        )
    )
    if not ok and current_sheet is not None:
        # Fallback: SetScale + SetProperties2 directly on ISheet
        try:
            _com_value(current_sheet, "SetScale", scale_num, scale_den, True, False)
            ok = True
        except Exception:
            pass
    if not ok:
        raise RuntimeError(f"SolidWorks could not configure sheet '{sheet_name}'")

    updated_sheet = _com_value(drawing, "GetCurrentSheet")
    return _sheet_properties(updated_sheet) if updated_sheet is not None else {
        "name": sheet_name,
        "width_mm": w_mm,
        "height_mm": h_mm,
        "scale_numerator": scale_num,
        "scale_denominator": scale_den,
        "projection": "first_angle" if first_angle else "third_angle",
    }


def manage_sheet(
    model: Any,
    action: str,
    *,
    sheet_name: str | None = None,
    new_name: str | None = None,
    paper_size: str = "A3",
    scale_numerator: float = 1.0,
    scale_denominator: float = 1.0,
    projection: str = "first_angle",
    custom_width_mm: float | None = None,
    custom_height_mm: float | None = None,
    sheet_format_path: str | None = None,
) -> dict[str, Any]:
    """Add, activate, configure, rename, or delete drawing sheets."""
    _require_drawing(model)
    drawing = _drawing_doc(model)
    op = require_text(action, "action").lower()
    if op not in {"add", "activate", "setup", "rename", "delete"}:
        raise ContractError("action must be one of: add, activate, setup, rename, delete")

    existing = [str(s) for s in _as_list(_com_value(drawing, "GetSheetNames"))]

    if op == "add":
        name = sheet_name.strip() if sheet_name and sheet_name.strip() else f"图纸{len(existing) + 1}"
        if name in existing:
            raise ContractError(f"Sheet '{name}' already exists")
        paper_key = _normalize_paper_size(paper_size)
        scale_num = require_positive(scale_numerator, "scale_numerator")
        scale_den = require_positive(scale_denominator, "scale_denominator")
        first_angle = _normalize_projection(projection)
        if paper_key == "CUSTOM":
            w_mm = require_positive(custom_width_mm, "custom_width_mm")
            h_mm = require_positive(custom_height_mm, "custom_height_mm")
            paper_enum, templ_enum = 12, 12
        else:
            spec = PAPER_PRESETS[paper_key]
            w_mm, h_mm = float(spec["width_mm"]), float(spec["height_mm"])
            paper_enum, templ_enum = int(spec["paper_size_enum"]), int(spec["template_enum"])
        fmt = ""
        if sheet_format_path:
            p = Path(require_text(sheet_format_path, "sheet_format_path")).expanduser().resolve()
            if not p.is_file():
                raise ContractError(f"Sheet format does not exist: {p}")
            fmt = str(p)
            templ_enum = 12
        else:
            try:
                cur = _com_value(drawing, "GetCurrentSheet")
                fmt = str(_com_value(cur, "GetTemplateName") or "")
                if fmt:
                    templ_enum = 12
            except Exception:
                fmt = ""

        created = False
        try:
            created = bool(
                _com_value(
                    drawing,
                    "NewSheet4",
                    name,
                    paper_enum,
                    templ_enum,
                    scale_num,
                    scale_den,
                    first_angle,
                    fmt,
                    w_mm * MM,
                    h_mm * MM,
                    "Default",
                    0.0,
                    0.0,
                    0.0,
                    0.0,
                    0,
                    0,
                )
            )
        except Exception:
            created = bool(
                _com_value(
                    drawing,
                    "NewSheet3",
                    name,
                    paper_enum,
                    templ_enum,
                    scale_num,
                    scale_den,
                    first_angle,
                    fmt,
                    w_mm * MM,
                    h_mm * MM,
                    "Default",
                )
            )
        if not created:
            raise RuntimeError(f"SolidWorks could not create sheet '{name}'")
        _com_value(drawing, "ActivateSheet", name)
        cur = _com_value(drawing, "GetCurrentSheet")
        return {
            "ok": True,
            "action": "add",
            "active_sheet": _sheet_properties(cur),
            "sheet_names": [str(s) for s in _as_list(_com_value(drawing, "GetSheetNames"))],
        }

    if op == "activate":
        target = require_text(sheet_name, "sheet_name")
        if target not in existing:
            raise ContractError(f"Sheet '{target}' does not exist. Available: {', '.join(existing)}")
        if not bool(_com_value(drawing, "ActivateSheet", target)):
            raise RuntimeError(f"SolidWorks could not activate sheet '{target}'")
        cur = _com_value(drawing, "GetCurrentSheet")
        return {
            "ok": True,
            "action": "activate",
            "active_sheet": _sheet_properties(cur),
            "sheet_names": existing,
        }

    if op == "setup":
        cur = _com_value(drawing, "GetCurrentSheet")
        target = sheet_name.strip() if sheet_name and sheet_name.strip() else str(_com_value(cur, "GetName"))
        if target not in existing:
            raise ContractError(f"Sheet '{target}' does not exist. Available: {', '.join(existing)}")
        _com_value(drawing, "ActivateSheet", target)
        info = _configure_sheet(
            drawing,
            target,
            paper_size=paper_size,
            scale_numerator=scale_numerator,
            scale_denominator=scale_denominator,
            projection=projection,
            custom_width_mm=custom_width_mm,
            custom_height_mm=custom_height_mm,
            template_name=sheet_format_path,
        )
        rebuild(model)
        return {
            "ok": True,
            "action": "setup",
            "active_sheet": info,
            "sheet_names": [str(s) for s in _as_list(_com_value(drawing, "GetSheetNames"))],
        }

    if op == "rename":
        cur = _com_value(drawing, "GetCurrentSheet")
        target = sheet_name.strip() if sheet_name and sheet_name.strip() else str(_com_value(cur, "GetName"))
        renamed = require_text(new_name, "new_name")
        if target not in existing:
            raise ContractError(f"Sheet '{target}' does not exist. Available: {', '.join(existing)}")
        if renamed in existing and renamed != target:
            raise ContractError(f"Sheet '{renamed}' already exists")
        _com_value(drawing, "ActivateSheet", target)
        cur = _com_value(drawing, "GetCurrentSheet")
        _com_value(cur, "SetName", renamed)
        return {
            "ok": True,
            "action": "rename",
            "previous_name": target,
            "active_sheet": _sheet_properties(cur),
            "sheet_names": [str(s) for s in _as_list(_com_value(drawing, "GetSheetNames"))],
        }

    # delete
    target = require_text(sheet_name, "sheet_name")
    if target not in existing:
        raise ContractError(f"Sheet '{target}' does not exist. Available: {', '.join(existing)}")
    if len(existing) <= 1:
        raise ContractError("Cannot delete the last remaining drawing sheet")
    model.ClearSelection2(True)
    selected = bool(
        model.Extension.SelectByID2(target, "SHEET", 0.0, 0.0, 0.0, False, 0, _safe_empty_callout(), 0)
    )
    if not selected:
        raise RuntimeError(f"Could not select sheet '{target}' for deletion")
    if not bool(_com_value(model, "DeleteSelection", False)):
        raise RuntimeError(f"SolidWorks refused to delete sheet '{target}'")
    remaining = [str(s) for s in _as_list(_com_value(drawing, "GetSheetNames"))]
    cur = _com_value(drawing, "GetCurrentSheet")
    return {
        "ok": True,
        "action": "delete",
        "deleted_sheet": target,
        "active_sheet": _sheet_properties(cur) if cur is not None else None,
        "sheet_names": remaining,
    }


# ---------------------------------------------------------------------------
# View Creation, Section View, Detail View, and View Editing
# ---------------------------------------------------------------------------

def _apply_view_style(
    view: Any,
    *,
    display_mode: str | None = None,
    tangent_edges: str | None = None,
    configuration: str | None = None,
    scale_numerator: float | None = None,
    scale_denominator: float | None = None,
    use_sheet_scale: bool | None = None,
) -> None:
    if configuration:
        try:
            view.ReferencedConfiguration = configuration
        except Exception:
            pass
    if use_sheet_scale is not None:
        try:
            view.UseSheetScale = 1 if use_sheet_scale else 0
        except Exception:
            pass
    if scale_numerator is not None and scale_denominator is not None:
        num = require_positive(scale_numerator, "scale_numerator")
        den = require_positive(scale_denominator, "scale_denominator")
        try:
            view.UseSheetScale = 0
        except Exception:
            pass
        try:
            _set_view_scale_ratio(view, num, den)
        except Exception:
            pass
    if display_mode is not None:
        key = require_text(display_mode, "display_mode").lower()
        if key not in DISPLAY_MODES:
            raise ContractError(
                f"Unsupported display_mode '{display_mode}'. Supported: {', '.join(DISPLAY_MODES)}"
            )
        mode_enum = DISPLAY_MODES[key]
        edges = key == "shaded_with_edges"
        try:
            _com_value(view, "SetDisplayMode4", False, mode_enum, False, edges, True)
        except Exception:
            try:
                _com_value(view, "SetDisplayMode3", False, mode_enum, False, edges)
            except Exception:
                pass
    if tangent_edges is not None:
        tkey = require_text(tangent_edges, "tangent_edges").lower()
        if tkey not in TANGENT_EDGE_MODES:
            raise ContractError(
                f"Unsupported tangent_edges '{tangent_edges}'. Supported: {', '.join(TANGENT_EDGE_MODES)}"
            )
        try:
            _com_value(view, "SetDisplayTangentEdges2", TANGENT_EDGE_MODES[tkey])
        except Exception:
            pass


def _create_named_view(
    drawing: Any,
    model_path: str,
    orientation: str,
    x_mm: float,
    y_mm: float,
) -> Any:
    key = orientation.strip().lower()
    candidates = STANDARD_VIEW_CANDIDATES.get(key, (orientation.strip(),))
    last_error: str | None = None
    for sw_name in candidates:
        try:
            view = _com_value(
                drawing,
                "CreateDrawViewFromModelView3",
                model_path,
                sw_name,
                x_mm * MM,
                y_mm * MM,
                0.0,
            )
            if view is not None:
                return view
        except Exception as exc:
            last_error = f"{sw_name}: {type(exc).__name__}: {exc}"
    raise RuntimeError(
        f"SolidWorks could not create view '{orientation}' for '{model_path}'"
        + (f" ({last_error})" if last_error else "")
    )


def _select_view(model: Any, view_name: str) -> bool:
    model.ClearSelection2(True)
    return bool(
        model.Extension.SelectByID2(
            view_name, "DRAWINGVIEW", 0.0, 0.0, 0.0, False, 0, _safe_empty_callout(), 0
        )
    )


def _rebalance_3view_positions(
    views_map: dict[str, Any],
    sheet_info: dict[str, Any],
    first_angle: bool,
    *,
    include_bom: bool = False,
) -> None:
    """Refine placed orthographic + iso view centers from actual GetOutline() boxes to prevent overlaps."""
    front = views_map.get("front")
    if front is None:
        return
    try:
        f_out = _as_list(_com_value(front, "GetOutline"))
        f_pos = _as_list(_com_value(front, "Position"))
        if len(f_out) < 4 or len(f_pos) < 2:
            return
    except Exception:
        return

    sheet_w = float(sheet_info["width_mm"])
    sheet_h = float(sheet_info["height_mm"])
    left_m, right_m, top_m, bottom_m = 25.0, 10.0, 10.0, 10.0
    tb_h = 56.0
    gap = 32.0 if sheet_w <= 300.0 else 42.0

    fw = (float(f_out[2]) - float(f_out[0])) * 1000.0
    fh = (float(f_out[3]) - float(f_out[1])) * 1000.0
    fx = float(f_pos[0]) * 1000.0
    fy = float(f_pos[1]) * 1000.0

    top_v = views_map.get("top")
    side_v = views_map.get("side")
    iso_v = views_map.get("isometric")

    th = fh
    if top_v is not None:
        try:
            t_out = _as_list(_com_value(top_v, "GetOutline"))
            th = max((float(t_out[3]) - float(t_out[1])) * 1000.0, 10.0)
        except Exception:
            pass
    sw = fw
    if side_v is not None:
        try:
            s_out = _as_list(_com_value(side_v, "GetOutline"))
            sw = max((float(s_out[2]) - float(s_out[0])) * 1000.0, 10.0)
        except Exception:
            pass

    # Center the orthographic pair nicely within left side of usable width
    usable_left = left_m + 14.0
    sh = fh
    if side_v is not None:
        try:
            s_out = _as_list(_com_value(side_v, "GetOutline"))
            sh = max((float(s_out[3]) - float(s_out[1])) * 1000.0, 10.0)
        except Exception:
            pass

    # Tighten horizontal/vertical gaps smoothly when needed so views never crowd title block/BOM
    gap_y = min(gap, max(22.0, (sheet_h - top_m - bottom_m - fh - th - 58.0) * 0.6))
    gap_x = min(gap, max(24.0, (sheet_w - left_m - right_m - fw - sw) * 0.22))

    if first_angle:
        # GB first-angle: Front=upper-left, Top=lower-left, Left=upper-middle
        new_fx = usable_left + fw * 0.5 + 12.0
        new_fy = min(sheet_h - top_m - fh * 0.5 - 24.0, sheet_h * 0.72)
        new_ty = max(bottom_m + th * 0.5 + 48.0, new_fy - fh * 0.5 - gap_y - th * 0.5)
        # Ensure minimum clear gap between Front bottom and Top top
        if new_fy - fh * 0.5 - (new_ty + th * 0.5) < 20.0:
            new_fy = min(sheet_h - top_m - fh * 0.5 - 16.0, new_ty + th * 0.5 + 24.0 + fh * 0.5)
        new_sx = new_fx + fw * 0.5 + gap_x + sw * 0.5
        new_sy = new_fy
    else:
        # ANSI third-angle: Front=lower-left, Top=upper-left, Right=lower-middle
        new_fx = usable_left + fw * 0.5 + 12.0
        new_fy = max(bottom_m + fh * 0.5 + 48.0, sheet_h * 0.34)
        new_ty = min(sheet_h - top_m - th * 0.5 - 20.0, new_fy + fh * 0.5 + gap_y + th * 0.5)
        new_sx = new_fx + fw * 0.5 + gap_x + sw * 0.5
        new_sy = new_fy

    try:
        _set_view_position(front, new_fx * MM, new_fy * MM)
    except Exception:
        pass
    if top_v is not None:
        try:
            _set_view_position(top_v, new_fx * MM, new_ty * MM)
        except Exception:
            pass
    if side_v is not None:
        try:
            _set_view_position(side_v, new_sx * MM, new_sy * MM)
        except Exception:
            pass
    if iso_v is not None:
        try:
            i_out = _as_list(_com_value(iso_v, "GetOutline"))
            iw = max((float(i_out[2]) - float(i_out[0])) * 1000.0, 20.0)
            ih = max((float(i_out[3]) - float(i_out[1])) * 1000.0, 20.0)
            if first_angle:
                if include_bom:
                    # Place Iso cleanly to the right of Top view and strictly below Side view, left of BOM/title block
                    iso_x = max(new_sx, new_fx + fw * 0.5 + gap_x + iw * 0.5)
                    # Keep Iso left of bottom-right BOM/title-block zone if needed, or above BOM
                    max_iso_y = new_sy - sh * 0.5 - 16.0 - ih * 0.5
                    min_iso_y = bottom_m + ih * 0.5 + 22.0
                    if max_iso_y >= min_iso_y:
                        iso_y = min(max_iso_y, max(min_iso_y, new_ty))
                    else:
                        # Place Iso cleanly to the right of Side view in upper-right clear zone
                        iso_x = min(sheet_w - right_m - iw * 0.5 - 14.0, new_sx + sw * 0.5 + 28.0 + iw * 0.5)
                        iso_y = new_sy
                else:
                    # Place Iso in lower-right above GB title block without overlapping Side view
                    iso_x = min(sheet_w - right_m - iw * 0.5 - 14.0, max(new_sx + sw * 0.5 + 22.0 + iw * 0.5, sheet_w - right_m - 72.0))
                    iso_y = max(bottom_m + tb_h + ih * 0.5 + 12.0, min(new_sy - sh * 0.5 - 14.0 - ih * 0.5, bottom_m + tb_h + ih * 0.5 + 22.0))
                    if iso_y + ih * 0.5 > new_sy - sh * 0.5 - 8.0:
                        iso_y = bottom_m + tb_h + ih * 0.5 + 10.0
            else:
                iso_x = min(sheet_w - right_m - iw * 0.5 - 14.0, new_sx + sw * 0.5 + 24.0 + iw * 0.5)
                iso_y = min(sheet_h - top_m - ih * 0.5 - 14.0, new_ty)
            _set_view_position(iso_v, iso_x * MM, iso_y * MM)
        except Exception:
            pass


def add_drawing_views(
    model: Any,
    *,
    model_path: str | None = None,
    layout_mode: str = "standard_3view_iso",
    view_orientation: str = "front",
    parent_view_name: str | None = None,
    projection_direction: str = "right",
    position_mm: list[float] | None = None,
    configuration: str | None = None,
    display_mode: str = "hidden_lines_removed",
    iso_display_mode: str = "shaded_with_edges",
    tangent_edges: str = "visible",
    scale_numerator: float | None = None,
    scale_denominator: float | None = None,
    flat_pattern_hide_bend_lines: bool = False,
    flip_view: bool = False,
    include_bom_clearance: bool = False,
) -> dict[str, Any]:
    """Place standard 3-views, isometric, single named, flat-pattern, projected, or auxiliary views."""
    _require_drawing(model)
    drawing = _drawing_doc(model)
    mode = require_text(layout_mode, "layout_mode").lower()
    if mode not in {"standard_3view", "standard_3view_iso", "single", "projected", "auxiliary", "flat_pattern"}:
        raise ContractError(
            "layout_mode must be one of: standard_3view, standard_3view_iso, single, projected, auxiliary, flat_pattern"
        )

    sheet = _com_value(drawing, "GetCurrentSheet")
    sheet_info = _sheet_properties(sheet) if sheet is not None else {
        "width_mm": 420.0,
        "height_mm": 297.0,
        "first_angle": True,
        "scale_numerator": 1.0,
        "scale_denominator": 1.0,
    }
    first_angle = bool(sheet_info.get("first_angle", True))
    created_views: list[Any] = []
    view_roles: list[str] = []

    if mode in {"standard_3view", "standard_3view_iso"}:
        src = str(Path(require_text(model_path, "model_path")).expanduser().resolve())
        if not Path(src).is_file():
            raise ContractError(f"Referenced 3D model does not exist: {src}")
        layout = compute_sheet_layout(
            sheet_info["width_mm"],
            sheet_info["height_mm"],
            first_angle=first_angle,
            include_bom=include_bom_clearance,
        )
        fx, fy = layout["front_mm"]
        tx, ty = layout["top_mm"]
        sx, sy = layout["side_mm"]
        ix, iy = layout["isometric_mm"]

        front_view = _create_named_view(drawing, src, "front", fx, fy)
        _apply_view_style(
            front_view,
            display_mode=display_mode,
            tangent_edges=tangent_edges,
            configuration=configuration,
            scale_numerator=scale_numerator,
            scale_denominator=scale_denominator,
        )
        created_views.append(front_view)
        view_roles.append("front")
        views_map: dict[str, Any] = {"front": front_view}

        # Project orthographic Top/Bottom and Left/Right directly from Front view for true alignment
        front_name = _view_name(front_view)
        _select_view(model, front_name)
        top_view = _com_value(drawing, "CreateUnfoldedViewAt3", tx * MM, ty * MM, 0.0, False)
        if top_view is None:
            top_view = _create_named_view(drawing, src, "top", tx, ty)
        _apply_view_style(
            top_view,
            display_mode=display_mode,
            tangent_edges=tangent_edges,
            configuration=configuration,
        )
        created_views.append(top_view)
        view_roles.append("top")
        views_map["top"] = top_view

        _select_view(model, front_name)
        side_view = _com_value(drawing, "CreateUnfoldedViewAt3", sx * MM, sy * MM, 0.0, False)
        if side_view is None:
            side_view = _create_named_view(
                drawing, src, "left" if first_angle else "right", sx, sy
            )
        _apply_view_style(
            side_view,
            display_mode=display_mode,
            tangent_edges=tangent_edges,
            configuration=configuration,
        )
        created_views.append(side_view)
        view_roles.append("side")
        views_map["side"] = side_view

        if mode == "standard_3view_iso":
            iso_view = _create_named_view(drawing, src, "isometric", ix, iy)
            _apply_view_style(
                iso_view,
                display_mode=iso_display_mode,
                tangent_edges=tangent_edges,
                configuration=configuration,
                scale_numerator=scale_numerator,
                scale_denominator=scale_denominator,
            )
            created_views.append(iso_view)
            view_roles.append("isometric")
            views_map["isometric"] = iso_view

        rebuild(model)
        _rebalance_3view_positions(
            views_map, sheet_info, first_angle, include_bom=include_bom_clearance
        )
        rebuild(model)

    elif mode == "single":
        src = str(Path(require_text(model_path, "model_path")).expanduser().resolve())
        if not Path(src).is_file():
            raise ContractError(f"Referenced 3D model does not exist: {src}")
        if position_mm is not None:
            px, py = _validate_point_2d(position_mm, "position_mm")
        else:
            px, py = sheet_info["width_mm"] * 0.5, sheet_info["height_mm"] * 0.5
        view = _create_named_view(drawing, src, view_orientation, px, py)
        _apply_view_style(
            view,
            display_mode=display_mode,
            tangent_edges=tangent_edges,
            configuration=configuration,
            scale_numerator=scale_numerator,
            scale_denominator=scale_denominator,
        )
        created_views.append(view)
        rebuild(model)

    elif mode == "flat_pattern":
        src = str(Path(require_text(model_path, "model_path")).expanduser().resolve())
        if not Path(src).is_file():
            raise ContractError(f"Referenced sheet-metal model does not exist: {src}")
        if position_mm is not None:
            px, py = _validate_point_2d(position_mm, "position_mm")
        else:
            px, py = sheet_info["width_mm"] * 0.45, sheet_info["height_mm"] * 0.55
        view = _com_value(
            drawing,
            "CreateFlatPatternViewFromModelView3",
            src,
            configuration or "",
            px * MM,
            py * MM,
            0.0,
            bool(flat_pattern_hide_bend_lines),
            bool(flip_view),
        )
        if view is None:
            raise RuntimeError(
                f"SolidWorks could not create flat-pattern view for '{src}'. Confirm the part is a sheet-metal model."
            )
        _apply_view_style(
            view,
            display_mode=display_mode,
            tangent_edges=tangent_edges,
            scale_numerator=scale_numerator,
            scale_denominator=scale_denominator,
        )
        created_views.append(view)
        rebuild(model)

    elif mode == "projected":
        parent = _find_view(drawing, require_text(parent_view_name, "parent_view_name"))
        p_name = _view_name(parent)
        p_out = _as_list(_com_value(parent, "GetOutline"))
        p_pos = _as_list(_com_value(parent, "Position"))
        if position_mm is not None:
            px, py = _validate_point_2d(position_mm, "position_mm")
        else:
            cx = float(p_pos[0]) * 1000.0 if len(p_pos) >= 2 else sheet_info["width_mm"] * 0.4
            cy = float(p_pos[1]) * 1000.0 if len(p_pos) >= 2 else sheet_info["height_mm"] * 0.5
            pw = (float(p_out[2]) - float(p_out[0])) * 1000.0 if len(p_out) >= 4 else 60.0
            ph = (float(p_out[3]) - float(p_out[1])) * 1000.0 if len(p_out) >= 4 else 60.0
            d = projection_direction.strip().lower()
            offset_x = pw + 40.0
            offset_y = ph + 40.0
            if d == "right":
                px, py = cx + offset_x, cy
            elif d == "left":
                px, py = cx - offset_x, cy
            elif d == "top":
                px, py = cx, cy + offset_y
            elif d == "bottom":
                px, py = cx, cy - offset_y
            else:
                raise ContractError("projection_direction must be right, left, top, or bottom")
        _select_view(model, p_name)
        view = _com_value(drawing, "CreateUnfoldedViewAt3", px * MM, py * MM, 0.0, False)
        if view is None:
            raise RuntimeError(f"SolidWorks could not project view from '{p_name}'")
        _apply_view_style(
            view,
            display_mode=display_mode,
            tangent_edges=tangent_edges,
            scale_numerator=scale_numerator,
            scale_denominator=scale_denominator,
        )
        created_views.append(view)
        rebuild(model)

    else:  # auxiliary
        if position_mm is None:
            px, py = sheet_info["width_mm"] * 0.65, sheet_info["height_mm"] * 0.65
        else:
            px, py = _validate_point_2d(position_mm, "position_mm")
        view = _com_value(
            drawing,
            "CreateAuxiliaryViewAt2",
            px * MM,
            py * MM,
            0.0,
            False,
            "A",
            True,
            bool(flip_view),
        )
        if view is None:
            raise RuntimeError(
                "SolidWorks could not create auxiliary view; ensure a linear reference edge is selected first"
            )
        _apply_view_style(
            view,
            display_mode=display_mode,
            tangent_edges=tangent_edges,
            scale_numerator=scale_numerator,
            scale_denominator=scale_denominator,
        )
        created_views.append(view)
        rebuild(model)

    summaries = []
    for idx, v in enumerate(created_views):
        item = _view_summary(v)
        if idx < len(view_roles):
            item["role"] = view_roles[idx]
        summaries.append(item)
    return {
        "ok": True,
        "layout_mode": mode,
        "created_count": len(created_views),
        "views": summaries,
    }


def add_section_view(
    model: Any,
    parent_view_name: str,
    *,
    cut_orientation: str = "vertical",
    cut_offset_mm: float = 0.0,
    cut_points_mm: list[list[float]] | None = None,
    label: str = "A",
    flip_direction: bool = False,
    not_aligned: bool = False,
    exclude_fasteners: bool = True,
    excluded_components: list[str] | None = None,
    section_depth_mm: float = 0.0,
    position_mm: list[float] | None = None,
) -> dict[str, Any]:
    """Create a native SolidWorks full, offset, or partial section view from a parent view."""
    _require_drawing(model)
    drawing = _drawing_doc(model)
    parent = _find_view(drawing, parent_view_name)
    p_name = _view_name(parent)
    label_text = require_text(label, "label")
    orient = require_text(cut_orientation, "cut_orientation").lower()
    if orient not in {"vertical", "horizontal", "custom"}:
        raise ContractError("cut_orientation must be vertical, horizontal, or custom")
    offset_mm = require_finite(cut_offset_mm, "cut_offset_mm")
    depth_mm = require_finite(section_depth_mm, "section_depth_mm")
    if depth_mm < 0:
        raise ContractError("section_depth_mm must be >= 0")

    p_out = _as_list(_com_value(parent, "GetOutline"))
    p_pos = _as_list(_com_value(parent, "Position"))
    if len(p_out) < 4:
        raise RuntimeError(f"Could not read outline bounds of parent view '{p_name}'")

    xmin_mm, ymin_mm, xmax_mm, ymax_mm = [float(v) * 1000.0 for v in p_out[:4]]
    cx_mm = (xmin_mm + xmax_mm) * 0.5
    cy_mm = (ymin_mm + ymax_mm) * 0.5
    vw_mm = max(xmax_mm - xmin_mm, 10.0)
    vh_mm = max(ymax_mm - ymin_mm, 10.0)
    margin = max(6.0, min(vw_mm, vh_mm) * 0.15)

    # Determine sheet-space cutting line points
    if orient == "custom":
        if not cut_points_mm or len(cut_points_mm) < 2:
            raise ContractError("cut_points_mm requires at least 2 points [[x1, y1], [x2, y2], ...] for custom cut")
        pts_mm = [_validate_point_2d(pt, f"cut_points_mm[{idx}]") for idx, pt in enumerate(cut_points_mm)]
    elif orient == "vertical":
        x_cut = cx_mm + offset_mm
        pts_mm = [(x_cut, ymin_mm - margin), (x_cut, ymax_mm + margin)]
    else:  # horizontal
        y_cut = cy_mm + offset_mm
        pts_mm = [(xmin_mm - margin, y_cut), (xmax_mm + margin, y_cut)]

    # Compute target placement in sheet coordinates
    sheet = _com_value(drawing, "GetCurrentSheet")
    sheet_info = _sheet_properties(sheet) if sheet is not None else {"width_mm": 420.0, "height_mm": 297.0}
    if position_mm is not None:
        place_x_mm, place_y_mm = _validate_point_2d(position_mm, "position_mm")
    else:
        # Place cleanly to the right of existing orthographic views without colliding
        all_views = _iter_sheet_views(drawing)
        max_same_row_x = xmax_mm
        for v in all_views:
            try:
                vo = _as_list(_com_value(v, "GetOutline"))
                if len(vo) >= 4:
                    v_ymid = (float(vo[1]) + float(vo[3])) * 500.0
                    if abs(v_ymid - cy_mm) < vh_mm * 0.9:
                        max_same_row_x = max(max_same_row_x, float(vo[2]) * 1000.0)
            except Exception:
                continue
        if orient == "vertical":
            place_x_mm = min(sheet_info["width_mm"] - max(38.0, vw_mm * 0.5 + 15.0), max_same_row_x + vw_mm * 0.5 + 28.0)
            place_y_mm = cy_mm
        else:
            place_x_mm = cx_mm
            place_y_mm = max(78.0, ymin_mm - max(35.0, vh_mm * 0.6))

    # Activate parent view and draw cutting line(s) in sheet coordinates (meters).
    # Verified on SolidWorks 2025: SketchManager.CreateLine inside ActivateView uses sheet meters directly.
    _com_value(drawing, "ActivateView", p_name)
    model.ClearSelection2(True)

    sm = model.SketchManager
    segments: list[Any] = []
    for idx in range(len(pts_mm) - 1):
        x1, y1 = pts_mm[idx][0] * MM, pts_mm[idx][1] * MM
        x2, y2 = pts_mm[idx + 1][0] * MM, pts_mm[idx + 1][1] * MM
        seg = _com_value(sm, "CreateLine", x1, y1, 0.0, x2, y2, 0.0)
        if seg is None:
            raise RuntimeError("SolidWorks failed to create section cutting sketch line")
        segments.append(seg)

    sel_data = _select_data(model)
    model.ClearSelection2(True)
    for idx, seg in enumerate(segments):
        _com_value(seg, "Select4", idx > 0, sel_data)

    options = 0
    if not_aligned:
        options |= 1  # swCreateSectionView_NotAligned
    if len(segments) > 1:
        options |= 2  # swCreateSectionView_OffsetSection
    if flip_direction:
        options |= 4  # swCreateSectionView_ChangeDirection
    if depth_mm > 0:
        options |= 16  # swCreateSectionView_Partial
    if exclude_fasteners:
        options |= 64  # swCreateSectionView_ExcludeFasteners

    excluded_arg: Any = tuple(excluded_components) if excluded_components else _empty_dispatch_array()
    section_view = _com_value(
        drawing,
        "CreateSectionViewAt5",
        place_x_mm * MM,
        place_y_mm * MM,
        0.0,
        label_text,
        options,
        excluded_arg,
        depth_mm * MM,
    )
    if section_view is None:
        raise RuntimeError(
            f"SolidWorks could not create section view '{label_text}-{label_text}' from '{p_name}'"
        )
    rebuild(model)
    return {
        "ok": True,
        "label": f"{label_text}-{label_text}",
        "parent_view": p_name,
        "cut_orientation": orient,
        "cut_points_mm": [[round(p[0], 2), round(p[1], 2)] for p in pts_mm],
        "view": _view_summary(section_view),
    }


def add_detail_view(
    model: Any,
    parent_view_name: str,
    *,
    radius_mm: float = 15.0,
    center_offset_mm: list[float] | None = None,
    circle_center_mm: list[float] | None = None,
    scale_numerator: float = 2.0,
    scale_denominator: float = 1.0,
    label: str = "B",
    position_mm: list[float] | None = None,
    full_outline: bool = True,
) -> dict[str, Any]:
    """Create a native SolidWorks detail (magnified) view from a parent view."""
    _require_drawing(model)
    drawing = _drawing_doc(model)
    parent = _find_view(drawing, parent_view_name)
    p_name = _view_name(parent)
    rad_mm = require_positive(radius_mm, "radius_mm")
    s_num = require_positive(scale_numerator, "scale_numerator")
    s_den = require_positive(scale_denominator, "scale_denominator")
    label_text = require_text(label, "label")

    p_out = _as_list(_com_value(parent, "GetOutline"))
    p_pos = _as_list(_com_value(parent, "Position"))
    xmin_mm, ymin_mm, xmax_mm, ymax_mm = (
        [float(v) * 1000.0 for v in p_out[:4]] if len(p_out) >= 4 else [80.0, 80.0, 160.0, 160.0]
    )
    vx_mm = float(p_pos[0]) * 1000.0 if len(p_pos) >= 2 else (xmin_mm + xmax_mm) * 0.5
    vy_mm = float(p_pos[1]) * 1000.0 if len(p_pos) >= 2 else (ymin_mm + ymax_mm) * 0.5

    if circle_center_mm is not None:
        ccx_mm, ccy_mm = _validate_point_2d(circle_center_mm, "circle_center_mm")
    elif center_offset_mm is not None:
        ox, oy = _validate_point_2d(center_offset_mm, "center_offset_mm")
        ccx_mm, ccy_mm = vx_mm + ox, vy_mm + oy
    else:
        ccx_mm, ccy_mm = (xmin_mm + xmax_mm) * 0.5, (ymin_mm + ymax_mm) * 0.5

    if position_mm is not None:
        place_x_mm, place_y_mm = _validate_point_2d(position_mm, "position_mm")
    else:
        sheet = _com_value(drawing, "GetCurrentSheet")
        sheet_info = _sheet_properties(sheet) if sheet is not None else {"width_mm": 420.0, "height_mm": 297.0}
        sw_mm = float(sheet_info["width_mm"])
        sh_mm = float(sheet_info["height_mm"])
        est_r = rad_mm * (s_num / s_den) + 8.0
        # Collect existing view bounding boxes + title block to pick a collision-free slot
        occupied: list[tuple[float, float, float, float]] = [
            (sw_mm - 190.0, 0.0, sw_mm, 64.0),  # GB title block zone
        ]
        for v in _iter_sheet_views(drawing):
            try:
                vo = _as_list(_com_value(v, "GetOutline"))
                if len(vo) >= 4:
                    occupied.append((float(vo[0]) * 1000.0, float(vo[1]) * 1000.0, float(vo[2]) * 1000.0, float(vo[3]) * 1000.0))
            except Exception:
                continue

        def _is_clear(cx: float, cy: float) -> bool:
            if cx - est_r < 30.0 or cx + est_r > sw_mm - 12.0:
                return False
            if cy - est_r < 20.0 or cy + est_r > sh_mm - 16.0:
                return False
            for ox1, oy1, ox2, oy2 in occupied:
                if not (cx + est_r + 6.0 < ox1 or cx - est_r - 6.0 > ox2 or cy + est_r + 6.0 < oy1 or cy - est_r - 6.0 > oy2):
                    return False
            return True

        candidates = [
            (xmax_mm + est_r + 36.0, max(98.0, ymin_mm - est_r - 22.0)),
            (sw_mm * 0.52, max(96.0, sh_mm * 0.34)),
            (sw_mm * 0.56, sh_mm * 0.36),
            (sw_mm * 0.80, sh_mm * 0.42),
            (sw_mm * 0.42, sh_mm * 0.36),
        ]
        place_x_mm, place_y_mm = candidates[0]
        for cand_x, cand_y in candidates:
            if _is_clear(cand_x, cand_y):
                place_x_mm, place_y_mm = cand_x, cand_y
                break

    _com_value(drawing, "ActivateView", p_name)
    model.ClearSelection2(True)
    sm = model.SketchManager
    circle = _com_value(sm, "CreateCircleByRadius", ccx_mm * MM, ccy_mm * MM, 0.0, rad_mm * MM)
    if circle is None:
        raise RuntimeError("SolidWorks failed to create detail circle sketch")
    sel_data = _select_data(model)
    model.ClearSelection2(True)
    _com_value(circle, "Select4", False, sel_data)

    detail_view = _com_value(
        drawing,
        "CreateDetailViewAt4",
        place_x_mm * MM,
        place_y_mm * MM,
        0.0,
        0,  # swDetailViewStyle_Standard
        s_num,
        s_den,
        label_text,
        0,  # swDetailingViewShowType_PerStandard
        bool(full_outline),
        False,
        False,
        0,
    )
    if detail_view is None:
        raise RuntimeError(f"SolidWorks could not create detail view '{label_text}' from '{p_name}'")
    rebuild(model)
    return {
        "ok": True,
        "label": label_text,
        "parent_view": p_name,
        "circle_center_mm": [round(ccx_mm, 2), round(ccy_mm, 2)],
        "radius_mm": rad_mm,
        "view": _view_summary(detail_view),
    }


def edit_drawing_view(
    model: Any,
    view_name: str,
    *,
    position_mm: list[float] | None = None,
    scale_numerator: float | None = None,
    scale_denominator: float | None = None,
    use_sheet_scale: bool | None = None,
    display_mode: str | None = None,
    tangent_edges: str | None = None,
    configuration: str | None = None,
    visible: bool | None = None,
    angle_deg: float | None = None,
    rename_to: str | None = None,
) -> dict[str, Any]:
    """Modify an existing drawing view's position, scale, display style, configuration, or name."""
    _require_drawing(model)
    drawing = _drawing_doc(model)
    view = _find_view(drawing, view_name)

    if position_mm is not None:
        px, py = _validate_point_2d(position_mm, "position_mm")
        _set_view_position(view, px * MM, py * MM)
    _apply_view_style(
        view,
        display_mode=display_mode,
        tangent_edges=tangent_edges,
        configuration=configuration,
        scale_numerator=scale_numerator,
        scale_denominator=scale_denominator,
        use_sheet_scale=use_sheet_scale,
    )
    if visible is not None:
        _com_value(view, "SetVisible", bool(visible), False)
    if angle_deg is not None:
        view.Angle = math.radians(require_finite(angle_deg, "angle_deg"))
    if rename_to is not None:
        new_label = require_text(rename_to, "rename_to")
        if not bool(_com_value(view, "SetName2", new_label)):
            raise RuntimeError(f"SolidWorks could not rename view '{view_name}' to '{new_label}'")

    rebuild(model)
    return {"ok": True, "view": _view_summary(view)}


# ---------------------------------------------------------------------------
# Model Items, Overall Dimensions, Tolerances, Centerlines & Center Marks
# ---------------------------------------------------------------------------

def insert_model_items(
    model: Any,
    *,
    view_name: str | None = None,
    include_marked_dimensions: bool = True,
    include_unmarked_dimensions: bool = False,
    include_hole_callouts: bool = True,
    include_hole_wizard_dimensions: bool = True,
    include_datums: bool = True,
    include_gdt: bool = True,
    include_surface_finish: bool = True,
    eliminate_duplicates: bool = True,
    hidden_feature_dims: bool = False,
    auto_arrange_dimensions: bool = True,
) -> dict[str, Any]:
    """Automatically import 3D model dimensions, hole callouts, and annotations into drawing views."""
    _require_drawing(model)
    drawing = _drawing_doc(model)

    all_views = view_name is None
    if view_name is not None:
        target = _find_view(drawing, view_name)
        _select_view(model, _view_name(target))
    else:
        model.ClearSelection2(True)

    types_mask = 0
    if include_marked_dimensions:
        types_mask |= 32768  # swInsertDimensionsMarkedForDrawing
    if include_unmarked_dimensions:
        types_mask |= 524288  # swInsertDimensionsNotMarkedForDrawing
    if include_hole_callouts:
        types_mask |= 1048576  # swInsertholeCallout
    if include_hole_wizard_dimensions:
        types_mask |= 65536 | 131072  # Profile + Location dims
    if include_datums:
        types_mask |= 2  # swInsertDatums
    if include_gdt:
        types_mask |= 32  # swInsertGTols
    if include_surface_finish:
        types_mask |= 128  # swInsertSFSymbols
    if types_mask == 0:
        raise ContractError("At least one model item category must be enabled")

    inserted = _as_list(
        _com_value(
            drawing,
            "InsertModelAnnotations3",
            0,  # swImportModelItemsFromEntireModel
            types_mask,
            all_views,
            bool(eliminate_duplicates),
            bool(hidden_feature_dims),
            False,
        )
    )

    arranged = False
    if auto_arrange_dimensions:
        try:
            # Select all dimensions on target view(s) and auto-arrange spacing
            sel_data = _select_data(model)
            views_to_align = [_find_view(drawing, view_name)] if view_name else _iter_sheet_views(drawing)
            for v in views_to_align:
                dims = _as_list(_com_value(v, "GetDisplayDimensions"))
                if not dims:
                    continue
                model.ClearSelection2(True)
                sel_any = False
                for dd in dims:
                    try:
                        ann = _com_value(dd, "GetAnnotation")
                        if ann is not None and _com_value(ann, "Select3", True, sel_data):
                            sel_any = True
                    except Exception:
                        continue
                if sel_any:
                    if bool(_com_value(model.Extension, "AlignDimensions", 0, 0.008)):
                        arranged = True
            model.ClearSelection2(True)
        except Exception:
            pass

    rebuild(model)
    total_dims = sum(
        int(_com_value(v, "GetDisplayDimensionCount")) if hasattr(v, "GetDisplayDimensionCount") else 0
        for v in _iter_sheet_views(drawing)
    )
    return {
        "ok": True,
        "scope": "all_views" if all_views else view_name,
        "inserted_item_count": len(inserted),
        "total_sheet_dimensions": total_dims,
        "auto_arranged": arranged,
    }


def _apply_tolerance_and_text(
    display_dim: Any,
    *,
    prefix: str | None = None,
    suffix: str | None = None,
    tolerance_type: str | None = None,
    tol_min_mm: float | None = None,
    tol_max_mm: float | None = None,
    hole_fit: str | None = None,
    shaft_fit: str | None = None,
) -> dict[str, Any]:
    applied: dict[str, Any] = {}
    if prefix is not None:
        _com_value(display_dim, "SetText", 1, str(prefix))
        applied["prefix"] = str(prefix)
    if suffix is not None:
        _com_value(display_dim, "SetText", 2, str(suffix))
        applied["suffix"] = str(suffix)

    if tolerance_type is not None:
        tkey = require_text(tolerance_type, "tolerance_type").lower()
        if tkey not in TOLERANCE_TYPES:
            raise ContractError(
                f"Unsupported tolerance_type '{tolerance_type}'. Supported: {', '.join(TOLERANCE_TYPES)}"
            )
        dim = _com_value(display_dim, "GetDimension2", 0)
        if dim is None:
            raise RuntimeError("Display dimension does not expose underlying IDimension")
        tol_enum = TOLERANCE_TYPES[tkey]
        _com_value(dim, "SetToleranceType", tol_enum)
        applied["tolerance_type"] = tkey
        if tkey in {"bilateral", "limit", "symmetric"}:
            tmax = require_finite(tol_max_mm if tol_max_mm is not None else 0.05, "tol_max_mm") * MM
            tmin = (
                tmax
                if tkey == "symmetric"
                else require_finite(tol_min_mm if tol_min_mm is not None else -0.05, "tol_min_mm") * MM
            )
            _com_value(dim, "SetToleranceValues", tmin, tmax)
            applied["tol_min_mm"] = round(tmin * 1000.0, 4)
            applied["tol_max_mm"] = round(tmax * 1000.0, 4)
        elif tkey in {"fit", "fit_with_tolerance", "fit_tolerance_only"}:
            hf = str(hole_fit or "")
            sf = str(shaft_fit or "")
            _com_value(dim, "SetToleranceFitValues", hf, sf)
            applied["hole_fit"] = hf
            applied["shaft_fit"] = sf
    return applied


def _collect_extreme_view_entities(view: Any) -> tuple[Any, Any, Any, Any, list[float]] | None:
    """Find leftmost, rightmost, bottommost, and topmost visible vertices/edges in sheet coordinates."""
    try:
        out = _as_list(_com_value(view, "GetOutline"))
        outline_mm = [float(v) * 1000.0 for v in out[:4]] if len(out) >= 4 else [0.0, 0.0, 100.0, 100.0]
    except Exception:
        outline_mm = [0.0, 0.0, 100.0, 100.0]

    try:
        xform = _com_value(view, "ModelToViewTransform")
        m_data = _as_list(_com_value(xform, "ArrayData")) if xform is not None else None
    except Exception:
        m_data = None

    def _project_pt(pt: list[float]) -> tuple[float, float]:
        if m_data and len(m_data) >= 13:
            # SolidWorks MathTransform ArrayData: 3x3 rotation [0..8], translation [9..11], scale [12]
            s = float(m_data[12]) if float(m_data[12]) != 0 else 1.0
            x = (m_data[0] * pt[0] + m_data[3] * pt[1] + m_data[6] * pt[2]) * s + m_data[9]
            y = (m_data[1] * pt[0] + m_data[4] * pt[1] + m_data[7] * pt[2]) * s + m_data[10]
            return x, y
        return pt[0], pt[1]

    comps = _as_list(_com_value(view, "GetVisibleComponents"))
    if not comps:
        comps = [None]

    candidates: list[tuple[float, float, Any]] = []
    for comp in comps:
        # Prefer visible vertices (cleanest point-to-point overall bounding dimension)
        for entity_type in (2, 1):  # 2=Vertex, 1=Edge
            try:
                entities = _as_list(_com_value(view, "GetVisibleEntities2", comp, entity_type))
            except Exception:
                entities = []
            for ent in entities:
                if ent is None:
                    continue
                try:
                    if entity_type == 2:
                        pt = _as_list(_com_value(ent, "GetPoint"))
                        if len(pt) >= 3:
                            sx, sy = _project_pt([float(pt[0]), float(pt[1]), float(pt[2])])
                            candidates.append((sx, sy, ent))
                    else:
                        sv = _com_value(ent, "GetStartVertex")
                        ev = _com_value(ent, "GetEndVertex")
                        pts = []
                        if sv is not None:
                            pts.append(_as_list(_com_value(sv, "GetPoint")))
                        if ev is not None:
                            pts.append(_as_list(_com_value(ev, "GetPoint")))
                        if pts and len(pts[0]) >= 3:
                            xs, ys = zip(*[_project_pt([float(p[0]), float(p[1]), float(p[2])]) for p in pts if len(p) >= 3])
                            candidates.append((sum(xs) / len(xs), sum(ys) / len(ys), ent))
                except Exception:
                    continue
            if len(candidates) >= 2:
                break

    if len(candidates) < 2:
        return None
    left_ent = min(candidates, key=lambda c: c[0])[2]
    right_ent = max(candidates, key=lambda c: c[0])[2]
    bot_ent = min(candidates, key=lambda c: c[1])[2]
    top_ent = max(candidates, key=lambda c: c[1])[2]
    return left_ent, right_ent, bot_ent, top_ent, outline_mm


def add_drawing_dimensions_and_marks(
    model: Any,
    *,
    view_name: str | None = None,
    exclude_overall_view_names: list[str] | None = None,
    add_center_marks: bool = True,
    add_centerlines: bool = True,
    extended_lines: bool = True,
    include_slots: bool = True,
    include_fillets: bool = False,
    add_overall_dimensions: bool = False,
    overall_offset_mm: float = 12.0,
    dimension_updates: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Insert center marks, centerlines, automatic overall view dimensions, and edit dimension tolerances."""
    _require_drawing(model)
    drawing = _drawing_doc(model)
    views = [_find_view(drawing, view_name)] if view_name else _iter_sheet_views(drawing)
    if not views:
        raise ContractError("Active sheet contains no drawing views")

    center_marks_applied: list[str] = []
    centerlines_applied: list[str] = []
    overall_dims_added: list[dict[str, Any]] = []
    updated_dims: list[dict[str, Any]] = []

    mark_type_mask = 1  # swAutoInsertCenterMarkType_Hole
    if include_fillets:
        mark_type_mask |= 2
    if include_slots:
        mark_type_mask |= 4

    for view in views:
        vname = _view_name(view)
        if add_center_marks:
            try:
                _select_view(model, vname)
                if bool(
                    _com_value(
                        view,
                        "AutoInsertCenterMarks2",
                        mark_type_mask,
                        0,
                        bool(include_slots),
                        bool(include_slots),
                        True,
                        0.0025,
                        0.0015,
                        bool(extended_lines),
                        True,
                        0.0,
                    )
                ):
                    center_marks_applied.append(vname)
            except Exception:
                pass

        if add_centerlines:
            try:
                _select_view(model, vname)
                cl = _com_value(drawing, "InsertCenterLine2")
                if cl is not None:
                    centerlines_applied.append(vname)
            except Exception:
                pass

        if add_overall_dimensions:
            # Skip isometric/shaded/section/detail views and explicitly excluded views
            excluded_set = set(exclude_overall_view_names or [])
            v_is_ortho = vname not in excluded_set
            if v_is_ortho and view_name is None:
                vtype_i = int(_com_value(view, "Type")) if hasattr(view, "Type") else 6
                if "iso" in vname.lower() or "等轴测" in vname or vtype_i not in {4, 6, 7}:
                    v_is_ortho = False
                else:
                    try:
                        if int(_com_value(view, "GetDisplayMode2")) in {3, 7}:
                            v_is_ortho = False
                    except Exception:
                        pass
            extremes = _collect_extreme_view_entities(view) if v_is_ortho else None
            if extremes is not None:
                left_ent, right_ent, bot_ent, top_ent, outline_mm = extremes
                xmin, ymin, xmax, ymax = outline_mm
                offset = require_positive(overall_offset_mm, "overall_offset_mm")
                sel_data = _select_data(model)

                # Horizontal overall width (strictly horizontal via AddHorizontalDimension2)
                if left_ent is not right_ent:
                    try:
                        model.ClearSelection2(True)
                        s1 = bool(_com_value(left_ent, "Select4", False, sel_data))
                        s2 = bool(_com_value(right_ent, "Select4", True, sel_data))
                        if s1 and s2:
                            dim_method = (
                                "AddHorizontalDimension2"
                                if hasattr(model, "AddHorizontalDimension2")
                                else "AddDimension2"
                            )
                            dd = _com_value(
                                model,
                                dim_method,
                                (xmin + xmax) * 0.5 * MM,
                                (ymax + offset) * MM,
                                0.0,
                            )
                            if dd is not None:
                                dim = _com_value(dd, "GetDimension2", 0)
                                val_mm = round(float(_com_value(dim, "SystemValue")) * 1000.0, 3) if dim else None
                                overall_dims_added.append(
                                    {"view": vname, "axis": "horizontal", "value_mm": val_mm}
                                )
                    except Exception:
                        pass

                # Vertical overall height (strictly vertical via AddVerticalDimension2)
                if bot_ent is not top_ent:
                    try:
                        model.ClearSelection2(True)
                        s1 = bool(_com_value(bot_ent, "Select4", False, sel_data))
                        s2 = bool(_com_value(top_ent, "Select4", True, sel_data))
                        if s1 and s2:
                            dim_method = (
                                "AddVerticalDimension2"
                                if hasattr(model, "AddVerticalDimension2")
                                else "AddDimension2"
                            )
                            dd = _com_value(
                                model,
                                dim_method,
                                (xmax + offset) * MM,
                                (ymin + ymax) * 0.5 * MM,
                                0.0,
                            )
                            if dd is not None:
                                dim = _com_value(dd, "GetDimension2", 0)
                                val_mm = round(float(_com_value(dim, "SystemValue")) * 1000.0, 3) if dim else None
                                overall_dims_added.append(
                                    {"view": vname, "axis": "vertical", "value_mm": val_mm}
                                )
                    except Exception:
                        pass

    if dimension_updates:
        # Match existing display dimensions by dimension full name or suffix
        all_dds: list[tuple[str, Any]] = []
        for v in views:
            for dd in _as_list(_com_value(v, "GetDisplayDimensions")):
                if dd is None:
                    continue
                try:
                    dim = _com_value(dd, "GetDimension2", 0)
                    dname = str(_com_value(dim, "FullName")) if dim is not None else ""
                except Exception:
                    dname = ""
                all_dds.append((dname, dd))

        for spec in dimension_updates:
            target_name = require_text(spec.get("dimension_name"), "dimension_name")
            matched = [
                (name, dd)
                for name, dd in all_dds
                if name == target_name or name.startswith(target_name + "@") or target_name in name
            ]
            if not matched:
                raise ContractError(f"Display dimension '{target_name}' not found on target views")
            m_name, m_dd = matched[0]
            changes = _apply_tolerance_and_text(
                m_dd,
                prefix=spec.get("prefix"),
                suffix=spec.get("suffix"),
                tolerance_type=spec.get("tolerance_type"),
                tol_min_mm=spec.get("tol_min_mm"),
                tol_max_mm=spec.get("tol_max_mm"),
                hole_fit=spec.get("hole_fit"),
                shaft_fit=spec.get("shaft_fit"),
            )
            updated_dims.append({"dimension_name": m_name, **changes})

    model.ClearSelection2(True)
    rebuild(model)
    return {
        "ok": True,
        "center_marks_views": center_marks_applied,
        "centerlines_views": centerlines_applied,
        "overall_dimensions_added": overall_dims_added,
        "updated_dimensions": updated_dims,
    }


# ---------------------------------------------------------------------------
# Annotations: Notes, Surface Finish, GD&T, Datum Tags, Title Block
# ---------------------------------------------------------------------------

def add_drawing_annotation(
    model: Any,
    annotation_type: str,
    *,
    position_mm: list[float] | None = None,
    text: str | None = None,
    lines: list[str] | None = None,
    preset: str | None = None,
    angle_deg: float = 0.0,
    # Surface finish
    symbol_type: str = "machining_required",
    max_roughness: str = "Ra 3.2",
    min_roughness: str = "",
    production_method: str = "",
    lay_symbol: str = "none",
    # GD&T
    gdt_symbol: str = "flatness",
    tolerance_value: str = "0.05",
    diameter_symbol: bool = False,
    material_condition: str = "",
    datum1: str = "",
    datum2: str = "",
    datum3: str = "",
    # Datum tag
    datum_label: str = "A",
    # Title block
    title_block_fields: dict[str, Any] | None = None,
    referenced_model: Any | None = None,
    app: Any | None = None,
) -> dict[str, Any]:
    """Add engineering notes, surface finish, GD&T frames, datum tags, or fill title block properties."""
    _require_drawing(model)
    drawing = _drawing_doc(model)
    kind = require_text(annotation_type, "annotation_type").lower()
    if kind not in {"note", "surface_finish", "gdt", "datum_tag", "title_block"}:
        raise ContractError(
            "annotation_type must be one of: note, surface_finish, gdt, datum_tag, title_block"
        )

    sheet = _com_value(drawing, "GetCurrentSheet")
    sheet_info = _sheet_properties(sheet) if sheet is not None else {"width_mm": 420.0, "height_mm": 297.0}

    if kind == "note":
        if preset:
            pkey = require_text(preset, "preset").lower()
            if pkey not in TECHNICAL_NOTE_PRESETS:
                raise ContractError(
                    f"Unsupported note preset '{preset}'. Supported: {', '.join(TECHNICAL_NOTE_PRESETS)}"
                )
            note_lines = list(TECHNICAL_NOTE_PRESETS[pkey])
            if lines:
                note_lines.extend(str(item) for item in lines)
            if text:
                note_lines.append(str(text))
            content = "\r\n".join(note_lines)
        elif lines:
            content = "\r\n".join(str(item) for item in lines)
        else:
            content = require_text(text, "text")

        if position_mm is not None:
            px, py = _validate_point_2d(position_mm, "position_mm")
        else:
            px, py = 30.0, 52.0

        model.ClearSelection2(True)
        note = _com_value(model, "InsertNote", content)
        if note is None:
            raise RuntimeError("SolidWorks failed to insert drawing note")
        try:
            ann = _com_value(note, "GetAnnotation")
            if ann is not None:
                _com_value(ann, "SetPosition2", px * MM, py * MM, 0.0)
        except Exception:
            pass
        if angle_deg:
            try:
                note.Angle = math.radians(require_finite(angle_deg, "angle_deg"))
            except Exception:
                pass
        rebuild(model)
        return {
            "ok": True,
            "annotation_type": "note",
            "position_mm": [px, py],
            "text": content,
        }

    if kind == "surface_finish":
        st_key = require_text(symbol_type, "symbol_type").lower()
        if st_key not in SURFACE_FINISH_TYPES:
            raise ContractError(
                f"Unsupported symbol_type '{symbol_type}'. Supported: {', '.join(SURFACE_FINISH_TYPES)}"
            )
        lay_key = require_text(lay_symbol, "lay_symbol").lower()
        if lay_key not in SURFACE_LAY_SYMBOLS:
            raise ContractError(
                f"Unsupported lay_symbol '{lay_symbol}'. Supported: {', '.join(SURFACE_LAY_SYMBOLS)}"
            )
        if position_mm is not None:
            px, py = _validate_point_2d(position_mm, "position_mm")
        else:
            px, py = sheet_info["width_mm"] - 45.0, sheet_info["height_mm"] - 22.0

        sf = _com_value(
            model.Extension,
            "InsertSurfaceFinishSymbol3",
            SURFACE_FINISH_TYPES[st_key],
            0,  # swNO_LEADER
            px * MM,
            py * MM,
            0.0,
            SURFACE_LAY_SYMBOLS[lay_key],
            0,  # swOPEN_ARROWHEAD
            "",
            "",
            str(production_method or ""),
            "",
            str(max_roughness or ""),
            str(min_roughness or ""),
            "",
        )
        if sf is None:
            raise RuntimeError("SolidWorks failed to insert surface finish symbol")
        try:
            ann = _com_value(sf, "GetAnnotation")
            if ann is not None:
                _com_value(ann, "SetPosition2", px * MM, py * MM, 0.0)
        except Exception:
            pass
        rebuild(model)
        return {
            "ok": True,
            "annotation_type": "surface_finish",
            "symbol_type": st_key,
            "max_roughness": max_roughness,
            "min_roughness": min_roughness,
            "position_mm": [px, py],
        }

    if kind == "gdt":
        sym_key = require_text(gdt_symbol, "gdt_symbol").lower()
        if sym_key not in GDT_SYMBOLS:
            raise ContractError(
                f"Unsupported gdt_symbol '{gdt_symbol}'. Supported: {', '.join(sorted(GDT_SYMBOLS))}"
            )
        mc_key = str(material_condition or "").strip().upper()
        if mc_key not in GDT_MATERIAL_CONDITIONS:
            raise ContractError("material_condition must be '', 'M'/'MMC', 'L'/'LMC', or 'S'/'RFS'")
        tol_text = require_text(tolerance_value, "tolerance_value")
        if position_mm is not None:
            px, py = _validate_point_2d(position_mm, "position_mm")
        else:
            px, py = sheet_info["width_mm"] * 0.5, sheet_info["height_mm"] * 0.85

        model.ClearSelection2(True)
        gtol = _com_value(model, "InsertGtol")
        if gtol is None:
            raise RuntimeError("SolidWorks failed to insert GD&T frame")
        _com_value(
            gtol,
            "SetFrameSymbols2",
            1,
            GDT_SYMBOLS[sym_key],
            bool(diameter_symbol),
            GDT_MATERIAL_CONDITIONS[mc_key],
            False,
            "",
            "",
            "",
            "",
        )
        try:
            _com_value(
                gtol,
                "SetFrameValues2",
                1,
                tol_text,
                "",
                str(datum1 or ""),
                str(datum2 or ""),
                str(datum3 or ""),
            )
        except Exception:
            _com_value(
                gtol,
                "SetFrameValues",
                1,
                tol_text,
                "",
                str(datum1 or ""),
                str(datum2 or ""),
                str(datum3 or ""),
            )
        try:
            ann = _com_value(gtol, "GetAnnotation")
            if ann is not None:
                _com_value(ann, "SetPosition2", px * MM, py * MM, 0.0)
        except Exception:
            pass
        rebuild(model)
        return {
            "ok": True,
            "annotation_type": "gdt",
            "gdt_symbol": sym_key,
            "tolerance_value": tol_text,
            "datums": [d for d in (datum1, datum2, datum3) if d],
            "position_mm": [px, py],
        }

    if kind == "datum_tag":
        lbl = require_text(datum_label, "datum_label")
        if position_mm is not None:
            px, py = _validate_point_2d(position_mm, "position_mm")
        else:
            px, py = sheet_info["width_mm"] * 0.35, sheet_info["height_mm"] * 0.5
        # SolidWorks InsertDatumTag2 requires a selected edge/entity on live COM; attach to first visible view edge if none selected.
        tag = None
        try:
            tag = _com_value(model, "InsertDatumTag2")
        except Exception:
            tag = None
        if tag is None:
            sel_data = _select_data(model)
            for v in _iter_sheet_views(drawing):
                comps = _as_list(_com_value(v, "GetVisibleComponents")) or [None]
                for comp in comps:
                    try:
                        edges = _as_list(_com_value(v, "GetVisibleEntities2", comp, 1))
                    except Exception:
                        edges = []
                    if edges:
                        model.ClearSelection2(True)
                        try:
                            if _com_value(edges[0], "Select4", False, sel_data):
                                tag = _com_value(model, "InsertDatumTag2")
                        except Exception:
                            tag = None
                    if tag is not None:
                        break
                if tag is not None:
                    break
        if tag is None:
            raise RuntimeError(
                "SolidWorks failed to insert datum tag; ensure the active sheet contains at least one view with selectable edges"
            )
        _com_value(tag, "SetLabel", lbl)
        try:
            ann = _com_value(tag, "GetAnnotation")
            if ann is not None:
                _com_value(ann, "SetPosition2", px * MM, py * MM, 0.0)
        except Exception:
            pass
        rebuild(model)
        return {
            "ok": True,
            "annotation_type": "datum_tag",
            "datum_label": lbl,
            "position_mm": [px, py],
        }

    # title_block: write standard GB + English custom properties to drawing (and referenced model if open)
    if not isinstance(title_block_fields, dict) or not title_block_fields:
        raise ContractError("title_block_fields must be a non-empty dictionary")

    alias_map = {
        "drawing_no": ("代号", "图样代号", "DrawingNo", "图号"),
        "part_name": ("名称", "图样名称", "Description", "PartName"),
        "material": ("材料", "Material"),
        "weight": ("重量", "Weight"),
        "scale": ("比例", "Scale"),
        "quantity": ("数量", "Qty"),
        "designer": ("设计", "DrawnBy"),
        "checker": ("审核", "CheckedBy"),
        "approver": ("批准", "ApprovedBy"),
        "date": ("日期", "Date"),
        "finish": ("表面处理", "Finish"),
        "revision": ("版本", "Revision"),
        "company": ("单位", "Company"),
    }

    props: dict[str, Any] = {}
    for k, v in title_block_fields.items():
        if v is None:
            continue
        norm_k = str(k).strip().lower()
        if norm_k in alias_map:
            for target_key in alias_map[norm_k]:
                props[target_key] = v
        else:
            props[str(k).strip()] = v

    # Auto-populate scale and date if absent
    if "比例" not in props and sheet_info.get("scale_text"):
        props["比例"] = sheet_info["scale_text"]
        props["Scale"] = sheet_info["scale_text"]
    if "日期" not in props:
        today = datetime.date.today().isoformat()
        props["日期"] = today
        props["Date"] = today

    # Auto-populate weight & material from referenced model if available
    ref_doc = referenced_model
    if ref_doc is None and app is not None:
        views = _iter_sheet_views(drawing)
        for v in views:
            try:
                ref_path = str(_com_value(v, "GetReferencedModelName") or "")
                if ref_path:
                    ref_doc = _com_value(app, "GetOpenDocumentByName", ref_path)
                    if ref_doc is not None:
                        break
            except Exception:
                continue

    if ref_doc is not None:
        if "重量" not in props:
            try:
                mp = get_mass_properties(ref_doc)
                if mp.get("mass_kg") is not None:
                    w_str = f"{float(mp['mass_kg']):.3f} kg"
                    props["重量"] = w_str
                    props["Weight"] = w_str
            except Exception:
                pass
        if "材料" not in props:
            try:
                mat = get_material(ref_doc)
                if mat.get("material_name"):
                    props["材料"] = str(mat["material_name"])
                    props["Material"] = str(mat["material_name"])
            except Exception:
                pass

    written_drawing = set_custom_properties(model, props)
    written_model = False
    if ref_doc is not None:
        try:
            set_custom_properties(ref_doc, props)
            written_model = True
        except Exception:
            pass

    rebuild(model)
    try:
        _com_value(drawing, "ForceRebuild")
    except Exception:
        pass

    return {
        "ok": True,
        "annotation_type": "title_block",
        "properties_written": props,
        "drawing_property_count": len(written_drawing.get("properties", {})),
        "synced_to_referenced_model": written_model,
    }


# ---------------------------------------------------------------------------
# Tables (BOM, General Parameter Table, Revision Table, Hole Table) & Balloons
# ---------------------------------------------------------------------------

def insert_drawing_table(
    model: Any,
    table_type: str,
    *,
    view_name: str | None = None,
    bom_type: str = "top_level_only",
    anchor: str = "top_right",
    position_mm: list[float] | None = None,
    template_path: str | None = None,
    configuration: str | None = None,
    auto_balloons: bool = False,
    balloon_layout: str = "square",
    balloon_style: str = "circular",
    ignore_multiple: bool = True,
    insert_magnetic_line: bool = True,
    title: str | None = None,
    headers: list[str] | None = None,
    rows: list[list[str]] | None = None,
    hole_tag_start: str = "A",
    settings: Any | None = None,
    app: Any | None = None,
) -> dict[str, Any]:
    """Insert BOM table + auto-balloons, general parameter table, revision table, or hole table."""
    _require_drawing(model)
    drawing = _drawing_doc(model)
    kind = require_text(table_type, "table_type").lower()
    if kind not in {"bom", "auto_balloons", "general", "revision", "hole_table"}:
        raise ContractError(
            "table_type must be one of: bom, auto_balloons, general, revision, hole_table"
        )

    anchor_key = require_text(anchor, "anchor").lower()
    if anchor_key not in ANCHOR_TYPES:
        raise ContractError(
            f"Unsupported anchor '{anchor}'. Supported: {', '.join(ANCHOR_TYPES)}"
        )
    anchor_enum = ANCHOR_TYPES[anchor_key]

    sheet = _com_value(drawing, "GetCurrentSheet")
    sheet_info = _sheet_properties(sheet) if sheet is not None else {"width_mm": 420.0, "height_mm": 297.0}

    def _default_table_pos() -> tuple[float, float]:
        if position_mm is not None:
            return _validate_point_2d(position_mm, "position_mm")
        if anchor_key == "top_right":
            return sheet_info["width_mm"] - 10.0, sheet_info["height_mm"] - 10.0
        if anchor_key == "bottom_right":
            # Seat cleanly flush above standard 56mm GB title block (+ 5mm bottom border)
            return sheet_info["width_mm"] - 5.0, 61.0
        if anchor_key == "top_left":
            return 30.0, sheet_info["height_mm"] - 10.0
        return 30.0, 20.0

    def _do_auto_balloons(target_view: Any) -> dict[str, Any]:
        vname = _view_name(target_view)
        lay_key = require_text(balloon_layout, "balloon_layout").lower()
        if lay_key not in BALLOON_LAYOUTS:
            raise ContractError(
                f"Unsupported balloon_layout '{balloon_layout}'. Supported: {', '.join(BALLOON_LAYOUTS)}"
            )
        sty_key = require_text(balloon_style, "balloon_style").lower()
        if sty_key not in BALLOON_STYLES:
            raise ContractError(
                f"Unsupported balloon_style '{balloon_style}'. Supported: {', '.join(BALLOON_STYLES)}"
            )
        _select_view(model, vname)
        balloons: list[Any] = []
        used_api = "AutoBalloon5"
        try:
            opts = _com_value(drawing, "CreateAutoBalloonOptions")
            opts.Layout = BALLOON_LAYOUTS[lay_key]
            opts.IgnoreMultiple = bool(ignore_multiple)
            opts.InsertMagneticLine = bool(insert_magnetic_line)
            opts.Style = BALLOON_STYLES[sty_key]
            opts.Size = 1  # swBF_1Char / tightest readable
            opts.UpperTextContent = 1  # swBalloonTextItemNumber
            opts.LeaderAttachmentToFaces = False
            balloons = _as_list(_com_value(drawing, "AutoBalloon5", opts))
        except Exception:
            used_api = "AutoBalloon4"
            balloons = _as_list(
                _com_value(
                    drawing,
                    "AutoBalloon4",
                    BALLOON_LAYOUTS[lay_key],
                    bool(ignore_multiple),
                    BALLOON_STYLES[sty_key],
                    1,
                    1,
                    "",
                    0,
                    "",
                    "",
                    False,
                )
            )
        return {
            "view": vname,
            "api": used_api,
            "balloon_count": len(balloons),
            "layout": lay_key,
            "style": sty_key,
            "magnetic_line": bool(insert_magnetic_line),
        }

    if kind == "auto_balloons":
        views = _iter_sheet_views(drawing)
        target_view = _find_view(drawing, view_name) if view_name else (views[0] if views else None)
        if target_view is None:
            raise ContractError("Active sheet has no drawing views for auto-ballooning")
        balloon_result = _do_auto_balloons(target_view)
        rebuild(model)
        return {"ok": True, "table_type": "auto_balloons", "balloons": balloon_result}

    if kind == "bom":
        views = _iter_sheet_views(drawing)
        target_view = _find_view(drawing, view_name) if view_name else (views[0] if views else None)
        if target_view is None:
            raise ContractError("Active sheet has no drawing views for BOM insertion")
        bkey = require_text(bom_type, "bom_type").lower()
        if bkey not in BOM_TYPES:
            raise ContractError(f"Unsupported bom_type '{bom_type}'. Supported: {', '.join(BOM_TYPES)}")
        bom_tpl = resolve_bom_template(template_path, settings, app)
        # GB bottom-up BOM template should anchor flush above GB title block (bottom_right, explicit coords)
        eff_anchor_key = anchor_key
        eff_anchor_enum = anchor_enum
        if position_mm is None and "gb-bom" in Path(bom_tpl).name.lower():
            eff_anchor_key = "bottom_right"
            eff_anchor_enum = ANCHOR_TYPES["bottom_right"]
            px, py = sheet_info["width_mm"] - 5.0, 61.0
        else:
            px, py = _default_table_pos()
        cfg = configuration or str(_com_value(target_view, "ReferencedConfiguration") or "Default")

        bom_ann = None
        try:
            bom_ann = _com_value(
                target_view,
                "InsertBomTable4",
                False,
                px * MM,
                py * MM,
                eff_anchor_enum,
                BOM_TYPES[bkey],
                cfg,
                bom_tpl,
                False,
                1,  # detailed numbering
                False,
            )
        except Exception:
            bom_ann = _com_value(
                target_view,
                "InsertBomTable3",
                False,
                px * MM,
                py * MM,
                eff_anchor_enum,
                BOM_TYPES[bkey],
                cfg,
                bom_tpl,
                False,
            )
        if bom_ann is None:
            raise RuntimeError(
                f"SolidWorks could not insert BOM table on view '{_view_name(target_view)}' (template='{bom_tpl}')"
            )
        try:
            ann = _com_value(bom_ann, "GetAnnotation")
            if ann is not None:
                _com_value(ann, "SetPosition2", px * MM, py * MM, 0.0)
        except Exception:
            pass

        table_data = _read_table_rows(bom_ann)
        balloon_result = _do_auto_balloons(target_view) if auto_balloons else None
        rebuild(model)
        return {
            "ok": True,
            "table_type": "bom",
            "view": _view_name(target_view),
            "bom_type": bkey,
            "template_path": bom_tpl,
            "anchor": eff_anchor_key,
            "position_mm": [px, py],
            "table": table_data,
            "balloons": balloon_result,
        }

    if kind == "general":
        if not rows and not headers:
            raise ContractError("general table requires headers and/or rows")
        grid: list[list[str]] = []
        if headers:
            grid.append([str(h) for h in headers])
        if rows:
            for r in rows:
                if not isinstance(r, (list, tuple)):
                    raise ContractError("Each item in rows must be a list of cell strings")
                grid.append([str(c) for c in r])
        row_count = len(grid)
        col_count = max(len(r) for r in grid)
        if col_count <= 0:
            raise ContractError("general table must have at least 1 column")
        px, py = _default_table_pos()

        tbl = None
        try:
            tbl = _com_value(
                model.Extension,
                "InsertGeneralTableAnnotation",
                False,
                px * MM,
                py * MM,
                anchor_enum,
                template_path or "",
                row_count,
                col_count,
            )
        except Exception:
            tbl = _com_value(
                drawing,
                "InsertTableAnnotation2",
                False,
                px * MM,
                py * MM,
                anchor_enum,
                template_path or "",
                row_count,
                col_count,
            )
        if tbl is None:
            raise RuntimeError("SolidWorks could not insert general table annotation")
        if title:
            try:
                tbl.Title = str(title)
                tbl.TitleVisible = True
            except Exception:
                pass
        for r_idx, r_vals in enumerate(grid):
            for c_idx, val in enumerate(r_vals):
                try:
                    tbl.Text(r_idx, c_idx, val)
                except Exception:
                    try:
                        tbl.SetText(r_idx, c_idx, val)
                    except Exception:
                        pass
        rebuild(model)
        return {
            "ok": True,
            "table_type": "general",
            "anchor": anchor_key,
            "position_mm": [px, py],
            "table": _read_table_rows(tbl),
        }

    if kind == "revision":
        px, py = _default_table_pos()
        rev = _com_value(
            sheet,
            "InsertRevisionTable2",
            position_mm is None,
            px * MM,
            py * MM,
            anchor_enum,
            template_path or "",
            1,  # circular symbol
            True,
        )
        if rev is None:
            raise RuntimeError("SolidWorks could not insert revision table")
        rebuild(model)
        return {
            "ok": True,
            "table_type": "revision",
            "anchor": anchor_key,
            "position_mm": [px, py],
            "table": _read_table_rows(rev),
        }

    # hole_table
    views = _iter_sheet_views(drawing)
    target_view = _find_view(drawing, view_name) if view_name else (views[0] if views else None)
    if target_view is None:
        raise ContractError("Active sheet has no drawing views for hole table insertion")
    px, py = _default_table_pos()
    ht = _com_value(
        target_view,
        "InsertHoleTable3",
        position_mm is None,
        px * MM,
        py * MM,
        anchor_enum,
        require_text(hole_tag_start, "hole_tag_start"),
        template_path or "",
        0,
        0,
        None,
    )
    if ht is None:
        raise RuntimeError(
            f"SolidWorks could not insert hole table on view '{_view_name(target_view)}'; select datum origin/holes or verify view has holes"
        )
    rebuild(model)
    return {
        "ok": True,
        "table_type": "hole_table",
        "view": _view_name(target_view),
        "anchor": anchor_key,
        "position_mm": [px, py],
        "table": _read_table_rows(ht),
    }


# ---------------------------------------------------------------------------
# Export Drawing (PDF with IExportPdfData, DWG, DXF, BMP preview)
# ---------------------------------------------------------------------------

def export_drawing(
    app: Any,
    model: Any,
    output_base_path: str,
    *,
    formats: list[str] | None = None,
    sheets: str | list[str] = "all",
    overwrite: bool = False,
    raw_save_fn: Any = None,
    capture_view_fn: Any = None,
    preview_width: int = 1920,
    preview_height: int = 1080,
) -> dict[str, Any]:
    """Export active drawing to PDF (multi-sheet, no viewer popup), DWG, DXF, and/or BMP preview."""
    _require_drawing(model)
    drawing = _drawing_doc(model)
    base = Path(require_text(output_base_path, "output_base_path")).expanduser().resolve()
    stem_dir = base.parent
    stem_name = base.stem if base.suffix else base.name
    stem_dir.mkdir(parents=True, exist_ok=True)

    fmt_list = [require_text(f, "format").lower().lstrip(".") for f in (formats or ["pdf", "dwg"])]
    supported = {"pdf", "dwg", "dxf", "bmp"}
    invalid = [f for f in fmt_list if f not in supported]
    if invalid:
        raise ContractError(f"Unsupported drawing export format(s): {invalid}. Supported: {sorted(supported)}")

    rebuild(model)
    exported: list[dict[str, Any]] = []

    for fmt in fmt_list:
        target = stem_dir / f"{stem_name}.{fmt}"
        if fmt == "bmp":
            if capture_view_fn is None:
                raise RuntimeError("capture_view helper was not provided for BMP export")
            cap = capture_view_fn(
                model,
                str(target),
                width=preview_width,
                height=preview_height,
                fit_view=True,
                overwrite=overwrite,
            )
            exported.append({"format": "bmp", "path": str(target), "bytes": cap.get("bytes", target.stat().st_size)})
            continue

        with protected_output(target, overwrite):
            model.ClearSelection2(True)
            saved_ok = False
            errors = 0
            warnings = 0

            if fmt == "pdf":
                # Prefer IExportPdfData so SolidWorks exports all requested sheets without popping up Adobe Reader
                try:
                    pdf_data = _com_value(app, "GetExportFileData", 1)  # swExportPdfData
                    if pdf_data is not None:
                        try:
                            pdf_data.ViewPdfAfterSaving = False
                        except Exception:
                            pass
                        try:
                            pdf_data.ExportAs3D = False
                        except Exception:
                            pass
                        if isinstance(sheets, list):
                            _com_value(pdf_data, "SetSheets", 3, tuple(str(s) for s in sheets))
                        elif str(sheets).lower() == "current":
                            _com_value(pdf_data, "SetSheets", 2, None)
                        else:
                            _com_value(pdf_data, "SetSheets", 1, None)

                        try:
                            import pythoncom
                            from win32com.client import VARIANT

                            err_var = VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
                            warn_var = VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
                            for args in (
                                (str(target), 0, 1, pdf_data, err_var, warn_var),
                                (str(target), 0, 1, pdf_data, 0, 0),
                                (str(target), 0, 1, pdf_data),
                            ):
                                try:
                                    res = model.Extension.SaveAs(*args)
                                    if isinstance(res, tuple):
                                        saved_ok = bool(res[0])
                                        errors = int(res[1]) if len(res) > 1 else 0
                                        warnings = int(res[2]) if len(res) > 2 else 0
                                    else:
                                        saved_ok = bool(res)
                                        errors = int(err_var.value)
                                        warnings = int(warn_var.value)
                                    if saved_ok and errors == 0:
                                        break
                                except Exception:
                                    continue
                        except ImportError:
                            res = model.Extension.SaveAs(str(target), 0, 1, pdf_data)
                            saved_ok = bool(res[0]) if isinstance(res, tuple) else bool(res)
                except Exception:
                    saved_ok = False

            if not saved_ok:
                if raw_save_fn is None:
                    raise RuntimeError(f"SolidWorks export failed for {target}")
                saved_ok, errors, warnings = raw_save_fn(model, target)

            if not saved_ok or errors or not target.exists() or target.stat().st_size <= 0:
                raise SafetyError(
                    "EXPORT_FAILED",
                    f"SolidWorks drawing export failed for {target} (errors={errors}, warnings={warnings})",
                )
        exported.append(
            {
                "format": fmt,
                "path": str(target),
                "bytes": target.stat().st_size,
                "warnings": warnings,
            }
        )

    return {
        "ok": True,
        "exported_count": len(exported),
        "exports": exported,
    }


# ---------------------------------------------------------------------------
# Flagship One-Click Engineering Drawing Orchestrator
# ---------------------------------------------------------------------------

def generate_engineering_drawing(
    app: Any,
    source_model_path: str | None,
    output_drawing_path: str,
    *,
    paper_size: str = "auto",
    template_path: str | None = None,
    projection: str = "first_angle",
    scale_numerator: float | None = None,
    scale_denominator: float | None = None,
    layout_mode: str = "standard_3view_iso",
    configuration: str | None = None,
    display_mode: str = "hidden_lines_removed",
    iso_display_mode: str = "shaded_with_edges",
    include_section_view: bool = False,
    section_orientation: str = "vertical",
    section_label: str = "A",
    detail_views: list[dict[str, Any]] | None = None,
    insert_model_items_flag: bool = True,
    add_overall_dimensions: bool = True,
    add_centerlines: bool = True,
    add_center_marks: bool = True,
    technical_notes: list[str] | None = None,
    note_preset: str | None = "auto",
    surface_finish_roughness: str | None = None,
    title_block_fields: dict[str, Any] | None = None,
    include_bom: bool | None = None,
    bom_type: str = "top_level_only",
    bom_template_path: str | None = None,
    include_balloons: bool | None = None,
    balloon_layout: str = "square",
    export_formats: list[str] | None = None,
    overwrite: bool = False,
    settings: Any | None = None,
    new_drawing_fn: Any = None,
    save_fn: Any = None,
    raw_save_fn: Any = None,
    capture_view_fn: Any = None,
) -> dict[str, Any]:
    """One-click end-to-end engineering drawing generation from a 3D part or assembly."""
    out_path = Path(require_text(output_drawing_path, "output_drawing_path")).expanduser().resolve()
    if out_path.suffix.lower() != ".slddrw":
        raise ContractError("output_drawing_path must end in .slddrw")
    if out_path.exists() and not overwrite:
        raise ContractError(f"Output drawing already exists: {out_path} (pass overwrite=true to replace)")

    # 1. Resolve source 3D model (either explicit path or active part/assembly)
    src_doc = None
    src_path: Path | None = None
    if source_model_path:
        src_path = Path(require_text(source_model_path, "source_model_path")).expanduser().resolve()
        if not src_path.is_file():
            raise ContractError(f"Source 3D model does not exist: {src_path}")
        if src_path.suffix.lower() not in {".sldprt", ".sldasm"}:
            raise ContractError("source_model_path must end in .sldprt or .sldasm")
        # Open or reuse already-open source document so we can read bbox/mass/material accurately
        try:
            src_doc = _com_value(app, "GetOpenDocumentByName", str(src_path))
        except Exception:
            src_doc = None
        if src_doc is None:
            doc_type = _DOC_PART if src_path.suffix.lower() == ".sldprt" else _DOC_ASSEMBLY
            opened = None
            try:
                res = app.OpenDoc6(str(src_path), doc_type, 1, "", 0, 0)
                opened = res[0] if isinstance(res, tuple) else res
            except Exception:
                try:
                    import pythoncom
                    from win32com.client import VARIANT

                    e_var = VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
                    w_var = VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
                    res = app.OpenDoc6(str(src_path), doc_type, 1, "", e_var, w_var)
                    opened = res[0] if isinstance(res, tuple) else res
                except ImportError:
                    opened = None
            src_doc = opened
    else:
        active = getattr(app, "ActiveDoc", None)
        if active is None or int(_com_value(active, "GetType")) not in {_DOC_PART, _DOC_ASSEMBLY}:
            raise ContractError(
                "Supply source_model_path (.SLDPRT/.SLDASM) or activate a saved 3D part/assembly first"
            )
        src_doc = active
        raw_p = str(_com_value(src_doc, "GetPathName") or "")
        if not raw_p:
            raise ContractError("Active 3D model must be saved on disk before generating a drawing")
        src_path = Path(raw_p).resolve()

    is_assembly = src_path.suffix.lower() == ".sldasm" or (
        src_doc is not None and int(_com_value(src_doc, "GetType")) == _DOC_ASSEMBLY
    )

    # Read 3D model bounding box & metadata for intelligent paper/scale/title-block selection
    bbox_size_mm = [100.0, 80.0, 50.0]
    if src_doc is not None:
        try:
            bbox = get_bounding_box(src_doc)
            if bbox.get("size_mm") and all(v > 0 for v in bbox["size_mm"]):
                bbox_size_mm = [float(v) for v in bbox["size_mm"]]
        except Exception:
            pass

    effective_bom = is_assembly if include_bom is None else bool(include_bom)
    effective_balloons = effective_bom if include_balloons is None else bool(include_balloons)

    sizing = choose_paper_and_scale(
        bbox_size_mm,
        paper_size=paper_size,
        include_section_view=include_section_view,
        include_bom=effective_bom,
    )
    chosen_paper = sizing["paper_size"]
    s_num = scale_numerator if scale_numerator is not None else sizing["scale_numerator"]
    s_den = scale_denominator if scale_denominator is not None else sizing["scale_denominator"]

    # 2. Create new drawing document
    resolved_template = resolve_drawing_template(
        chosen_paper, template_path=template_path, settings=settings, app=app
    )
    if new_drawing_fn is None:
        raise RuntimeError("new_drawing_fn callback is required")
    drawing_model = new_drawing_fn(app, resolved_template)
    drawing = _drawing_doc(drawing_model)

    cur_sheet = _com_value(drawing, "GetCurrentSheet")
    cur_sheet_name = str(_com_value(cur_sheet, "GetName")) if cur_sheet is not None else "图纸1"
    sheet_info = _configure_sheet(
        drawing,
        cur_sheet_name,
        paper_size=chosen_paper,
        scale_numerator=s_num,
        scale_denominator=s_den,
        projection=projection,
    )

    step_notes: list[str] = []

    # 3. Place views
    views_res = add_drawing_views(
        drawing_model,
        model_path=str(src_path),
        layout_mode=layout_mode,
        configuration=configuration,
        display_mode=display_mode,
        iso_display_mode=iso_display_mode,
        include_bom_clearance=effective_bom,
    )
    created_views = views_res["views"]
    front_view_name = created_views[0]["name"] if created_views else None

    # 4. Optional section view
    section_res = None
    if include_section_view and front_view_name:
        try:
            section_res = add_section_view(
                drawing_model,
                front_view_name,
                cut_orientation=section_orientation,
                label=section_label,
                exclude_fasteners=is_assembly,
            )
        except Exception as exc:
            step_notes.append(f"section_view skipped: {exc}")

    # 5. Optional detail views
    detail_results: list[dict[str, Any]] = []
    if detail_views and front_view_name:
        for idx, dspec in enumerate(detail_views):
            try:
                detail_results.append(
                    add_detail_view(
                        drawing_model,
                        str(dspec.get("parent_view_name") or front_view_name),
                        radius_mm=float(dspec.get("radius_mm", 12.0)),
                        center_offset_mm=dspec.get("center_offset_mm"),
                        circle_center_mm=dspec.get("circle_center_mm"),
                        scale_numerator=float(dspec.get("scale_numerator", 2.0)),
                        scale_denominator=float(dspec.get("scale_denominator", 1.0)),
                        label=str(dspec.get("label") or chr(ord("B") + idx)),
                        position_mm=dspec.get("position_mm"),
                    )
                )
            except Exception as exc:
                step_notes.append(f"detail_view[{idx}] skipped: {exc}")

    # 6. Auto-insert model items + overall dims + center marks/centerlines
    model_items_res = None
    if insert_model_items_flag and not is_assembly:
        try:
            model_items_res = insert_model_items(
                drawing_model,
                include_marked_dimensions=True,
                include_hole_callouts=True,
                eliminate_duplicates=True,
                auto_arrange_dimensions=True,
            )
        except Exception as exc:
            step_notes.append(f"insert_model_items warning: {exc}")

    marks_res = None
    iso_names = [v["name"] for v in created_views if v.get("role") == "isometric"]
    if add_center_marks or add_centerlines or add_overall_dimensions:
        try:
            marks_res = add_drawing_dimensions_and_marks(
                drawing_model,
                view_name=None,
                exclude_overall_view_names=iso_names,
                add_center_marks=add_center_marks,
                add_centerlines=add_centerlines,
                add_overall_dimensions=add_overall_dimensions,
            )
        except Exception as exc:
            step_notes.append(f"dimensions_and_marks warning: {exc}")

    # 7. Technical requirements notes + optional general surface roughness symbol
    layout_coords = compute_sheet_layout(
        sheet_info["width_mm"],
        sheet_info["height_mm"],
        first_angle=bool(sheet_info.get("first_angle", True)),
        paper_size=chosen_paper,
        include_section_view=include_section_view,
        include_bom=effective_bom,
    )
    notes_res = None
    resolved_preset = note_preset
    if resolved_preset == "auto":
        resolved_preset = "assembly" if is_assembly else "machining"
    if technical_notes or resolved_preset:
        try:
            notes_res = add_drawing_annotation(
                drawing_model,
                "note",
                position_mm=layout_coords["notes_mm"],
                lines=technical_notes,
                preset=resolved_preset if not technical_notes else None,
            )
        except Exception as exc:
            step_notes.append(f"technical_notes warning: {exc}")

    sf_res = None
    if surface_finish_roughness:
        try:
            sf_res = add_drawing_annotation(
                drawing_model,
                "surface_finish",
                max_roughness=surface_finish_roughness,
            )
        except Exception as exc:
            step_notes.append(f"surface_finish warning: {exc}")

    # 8. BOM + Auto-balloons (for assemblies or explicit request)
    bom_res = None
    if effective_bom and front_view_name:
        # Prefer isometric view for assembly balloons if present, else front view
        balloon_view_name = front_view_name
        for v in created_views:
            if "iso" in v.get("name", "").lower() or "等轴测" in v.get("name", ""):
                balloon_view_name = v["name"]
                break
        try:
            bom_res = insert_drawing_table(
                drawing_model,
                "bom",
                view_name=balloon_view_name,
                bom_type=bom_type,
                anchor=layout_coords["bom_anchor"],
                template_path=bom_template_path,
                configuration=configuration,
                auto_balloons=effective_balloons,
                balloon_layout=balloon_layout,
                settings=settings,
                app=app,
            )
        except Exception as exc:
            step_notes.append(f"bom/balloons warning: {exc}")

    # 9. Title block properties
    tb_fields = dict(title_block_fields or {})
    tb_fields.setdefault("part_name", src_path.stem)
    tb_fields.setdefault("drawing_no", src_path.stem)
    tb_res = None
    try:
        tb_res = add_drawing_annotation(
            drawing_model,
            "title_block",
            title_block_fields=tb_fields,
            referenced_model=src_doc,
            app=app,
        )
    except Exception as exc:
        step_notes.append(f"title_block warning: {exc}")

    # 10. Rebuild, save .SLDDRW, and export requested formats (PDF/DWG/DXF/BMP)
    rebuild(drawing_model)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if save_fn is None:
        raise RuntimeError("save_fn callback is required")
    ok, errors, warnings = save_fn(drawing_model, out_path, overwrite)
    if not ok or not out_path.exists() or out_path.stat().st_size <= 0:
        raise SafetyError(
            "SAVE_FAILED",
            f"SolidWorks could not save generated drawing to {out_path} (errors={errors}, warnings={warnings})",
        )

    exports_res = None
    if export_formats:
        exports_res = export_drawing(
            app,
            drawing_model,
            str(out_path),
            formats=export_formats,
            sheets="all",
            overwrite=overwrite,
            raw_save_fn=raw_save_fn,
            capture_view_fn=capture_view_fn,
        )

    inspection = inspect_drawing(
        drawing_model,
        include_dimensions=True,
        include_notes=True,
        include_tables=True,
    )
    return {
        "ok": True,
        "drawing_model": drawing_model,
        "source_model": str(src_path),
        "source_document_type": "assembly" if is_assembly else "part",
        "source_bbox_mm": [round(v, 2) for v in bbox_size_mm],
        "path": str(out_path),
        "bytes": out_path.stat().st_size,
        "template_used": str(resolved_template),
        "paper_size": chosen_paper,
        "sheet": sheet_info,
        "views_created": views_res,
        "section_view": section_res,
        "detail_views": detail_results,
        "model_items": model_items_res,
        "dimensions_and_marks": marks_res,
        "technical_notes": notes_res,
        "surface_finish": sf_res,
        "bom": bom_res,
        "title_block": tb_res,
        "exports": exports_res,
        "inspection": inspection,
        "warnings": step_notes,
    }
