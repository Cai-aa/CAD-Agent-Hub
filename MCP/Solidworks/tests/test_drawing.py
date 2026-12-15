from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any

from solidworks_mcp.config import Settings
from solidworks_mcp.contracts import ContractError
from solidworks_mcp.drawing import (
    choose_paper_and_scale,
    compute_sheet_layout,
    list_drawing_templates,
    resolve_bom_template,
    resolve_drawing_template,
)
from solidworks_mcp.executor import SolidWorksExecutor
from solidworks_mcp.safety import SafetyError


class FakeAnnotation:
    def __init__(self, name: str = "Ann1") -> None:
        self.name = name
        self.position = (0.0, 0.0, 0.0)
        self.selected = False

    def SetPosition2(self, x: float, y: float, z: float) -> bool:
        self.position = (x, y, z)
        return True

    def GetPosition(self) -> tuple[float, float, float]:
        return self.position

    def Select3(self, append: bool, data: Any) -> bool:
        self.selected = True
        return True

    def GetName(self) -> str:
        return self.name


class FakeDimension:
    def __init__(self, full_name: str, value_m: float) -> None:
        self.FullName = full_name
        self.SystemValue = value_m
        self.tol_type = 0
        self.tol_values = (0.0, 0.0)
        self.fit_values = ("", "")

    def SetToleranceType(self, new_type: int) -> bool:
        self.tol_type = new_type
        return True

    def SetToleranceValues(self, tmin: float, tmax: float) -> bool:
        self.tol_values = (tmin, tmax)
        return True

    def SetToleranceFitValues(self, hole: str, shaft: str) -> bool:
        self.fit_values = (hole, shaft)
        return True


class FakeDisplayDimension:
    def __init__(self, full_name: str, value_m: float) -> None:
        self._dim = FakeDimension(full_name, value_m)
        self._ann = FakeAnnotation(full_name)
        self.texts: dict[int, str] = {1: "", 2: ""}

    def GetDimension2(self, index: int) -> FakeDimension:
        return self._dim

    def SetText(self, which: int, text: str) -> None:
        self.texts[which] = text

    def GetText(self, which: int) -> str:
        return self.texts.get(which, "")

    def GetAnnotation(self) -> FakeAnnotation:
        return self._ann


class FakeNote:
    def __init__(self, text: str) -> None:
        self._text = text
        self.Angle = 0.0
        self._ann = FakeAnnotation("Note")

    def GetText(self) -> str:
        return self._text

    def SetText(self, text: str) -> bool:
        self._text = text
        return True

    def GetAnnotation(self) -> FakeAnnotation:
        return self._ann


class FakeGtol:
    def __init__(self) -> None:
        self.symbols: list[Any] = []
        self.values: list[Any] = []
        self._ann = FakeAnnotation("Gtol")

    def SetFrameSymbols2(self, *args: Any) -> None:
        self.symbols.append(args)

    def SetFrameValues2(self, *args: Any) -> bool:
        self.values.append(args)
        return True

    def GetAnnotation(self) -> FakeAnnotation:
        return self._ann


class FakeDatumTag:
    def __init__(self) -> None:
        self.label = ""
        self._ann = FakeAnnotation("Datum")

    def SetLabel(self, label: str) -> bool:
        self.label = label
        return True

    def GetLabel(self) -> str:
        return self.label

    def GetAnnotation(self) -> FakeAnnotation:
        return self._ann


class FakeTableAnnotation:
    def __init__(self, rows: int, cols: int, title: str = "") -> None:
        self.RowCount = rows
        self.ColumnCount = cols
        self.Title = title
        self.TitleVisible = bool(title)
        self._cells: dict[tuple[int, int], str] = {}

    def Text(self, r: int, c: int, val: str | None = None) -> str:
        if val is not None:
            self._cells[(r, c)] = val
            return val
        return self._cells.get((r, c), "")

    def DisplayedText(self, r: int, c: int) -> str:
        return self._cells.get((r, c), "")


class FakeVertex:
    def __init__(self, x: float, y: float, z: float = 0.0) -> None:
        self._pt = (x, y, z)
        self.selected = False

    def GetPoint(self) -> tuple[float, float, float]:
        return self._pt

    def Select4(self, append: bool, data: Any) -> bool:
        self.selected = True
        return True


class FakeTransform:
    def __init__(self, tx: float, ty: float, scale: float = 1.0) -> None:
        self.ArrayData = (
            1.0, 0.0, 0.0,
            0.0, 1.0, 0.0,
            0.0, 0.0, 1.0,
            tx, ty, 0.0,
            scale,
        )


class FakeDrawingView:
    def __init__(
        self,
        name: str,
        model_path: str,
        x_m: float,
        y_m: float,
        view_type: int = 6,
        base_view: Any | None = None,
    ) -> None:
        self._name = name
        self._model_path = model_path
        self.Position = (x_m, y_m)
        self.ScaleRatio = (1.0, 1.0)
        self.ScaleDecimal = 1.0
        self.UseSheetScale = 1
        self.ReferencedConfiguration = "Default"
        self.Type = view_type
        self.Angle = 0.0
        self.visible = True
        self._display_mode = 2
        self._tangent_edges = 2
        self._base_view = base_view
        self.dims: list[FakeDisplayDimension] = []
        self.notes: list[FakeNote] = []
        self.tables: list[FakeTableAnnotation] = []
        self.center_marks_count = 0
        self.centerlines_count = 0
        self.vertices = [
            FakeVertex(-0.05, -0.04, 0.0),
            FakeVertex(0.05, -0.04, 0.0),
            FakeVertex(0.05, 0.04, 0.0),
            FakeVertex(-0.05, 0.04, 0.0),
        ]

    @property
    def ModelToViewTransform(self) -> FakeTransform:
        return FakeTransform(self.Position[0], self.Position[1], self.ScaleDecimal)

    def GetName2(self) -> str:
        return self._name

    def SetName2(self, new_name: str) -> bool:
        self._name = new_name
        return True

    def GetOutline(self) -> tuple[float, float, float, float]:
        cx, cy = self.Position
        return (cx - 0.04, cy - 0.03, cx + 0.04, cy + 0.03)

    def GetDisplayMode2(self) -> int:
        return self._display_mode

    def SetDisplayMode4(self, use_parent: bool, mode: int, faceted: bool, edges: bool, hq: bool) -> bool:
        self._display_mode = mode
        return True

    def SetDisplayTangentEdges2(self, mode: int) -> None:
        self._tangent_edges = mode

    def GetReferencedModelName(self) -> str:
        return self._model_path

    def GetBaseView(self) -> Any:
        return self._base_view

    def SetVisible(self, vis: bool, dependents: bool) -> None:
        self.visible = vis

    def GetDisplayDimensions(self) -> list[FakeDisplayDimension]:
        return list(self.dims)

    def GetDisplayDimensionCount(self) -> int:
        return len(self.dims)

    def GetNotes(self) -> list[FakeNote]:
        return list(self.notes)

    def GetNoteCount(self) -> int:
        return len(self.notes)

    def GetCenterLineCount(self) -> int:
        return self.centerlines_count

    def GetCenterMarkCount(self) -> int:
        return self.center_marks_count

    def GetGTolCount(self) -> int:
        return 0

    def GetSFSymbolCount(self) -> int:
        return 0

    def GetDatumTagCount(self) -> int:
        return 0

    def GetTableAnnotations(self) -> list[FakeTableAnnotation]:
        return list(self.tables)

    def GetVisibleComponents(self) -> list[Any]:
        return ["comp1"]

    def GetVisibleEntities2(self, comp: Any, entity_type: int) -> list[Any]:
        if entity_type == 2:
            return list(self.vertices)
        return []

    def AutoInsertCenterMarks2(self, *args: Any) -> bool:
        self.center_marks_count += 2
        return True

    def InsertBomTable4(self, *args: Any) -> FakeTableAnnotation:
        tbl = FakeTableAnnotation(3, 4, "明细表")
        tbl.Text(0, 0, "序号")
        tbl.Text(0, 1, "代号")
        tbl.Text(0, 2, "名称")
        tbl.Text(0, 3, "数量")
        tbl.Text(1, 0, "1")
        tbl.Text(1, 1, "P01")
        tbl.Text(1, 2, "底座")
        tbl.Text(1, 3, "1")
        tbl.Text(2, 0, "2")
        tbl.Text(2, 1, "P02")
        tbl.Text(2, 2, "齿轮")
        tbl.Text(2, 3, "2")
        self.tables.append(tbl)
        return tbl

    def InsertHoleTable3(self, *args: Any) -> FakeTableAnnotation:
        tbl = FakeTableAnnotation(2, 4, "孔表")
        tbl.Text(0, 0, "标记")
        tbl.Text(0, 1, "X位置")
        tbl.Text(0, 2, "Y位置")
        tbl.Text(0, 3, "大小")
        tbl.Text(1, 0, "A1")
        tbl.Text(1, 1, "20")
        tbl.Text(1, 2, "15")
        tbl.Text(1, 3, "Ø6 THRU")
        self.tables.append(tbl)
        return tbl


class FakeSheet:
    def __init__(self, name: str = "图纸1", width_m: float = 0.420, height_m: float = 0.297) -> None:
        self._name = name
        self.paper_enum = 8
        self.template_enum = 8
        self.scale1 = 1.0
        self.scale2 = 1.0
        self.first_angle = True
        self.width_m = width_m
        self.height_m = height_m
        self.template_name = "a3 - gb.slddrt"
        self.views: list[FakeDrawingView] = []
        self.tables: list[FakeTableAnnotation] = []

    def GetName(self) -> str:
        return self._name

    def SetName(self, name: str) -> None:
        self._name = name

    def GetProperties2(self) -> tuple[Any, ...]:
        return (
            self.paper_enum,
            self.template_enum,
            self.scale1,
            self.scale2,
            self.first_angle,
            self.width_m,
            self.height_m,
            False,
        )

    def GetTemplateName(self) -> str:
        return self.template_name

    def GetViews(self) -> list[FakeDrawingView]:
        return list(self.views)

    def InsertRevisionTable2(self, *args: Any) -> FakeTableAnnotation:
        tbl = FakeTableAnnotation(2, 4, "修订表")
        tbl.Text(0, 0, "版本")
        tbl.Text(0, 1, "说明")
        tbl.Text(1, 0, "A")
        tbl.Text(1, 1, "初始发布")
        self.tables.append(tbl)
        return tbl


class FakeSketchSegment:
    def __init__(self) -> None:
        self.selected = False

    def Select4(self, append: bool, data: Any) -> bool:
        self.selected = True
        return True


class FakeSketchManager:
    def CreateLine(self, *args: Any) -> FakeSketchSegment:
        return FakeSketchSegment()

    def CreateCircleByRadius(self, *args: Any) -> FakeSketchSegment:
        return FakeSketchSegment()


class FakeCustomPropertyManager:
    def __init__(self) -> None:
        self.data: dict[str, tuple[int, str]] = {}

    def GetNames(self) -> list[str]:
        return list(self.data.keys())

    def Get6(self, name: str, use_cached: bool, raw: Any = None, resolved: Any = None, was_resolved: Any = None, link: Any = None) -> Any:
        val = self.data.get(name, (30, ""))[1]
        if raw is not None and hasattr(raw, "value"):
            raw.value = val
            if resolved is not None and hasattr(resolved, "value"):
                resolved.value = val
            if was_resolved is not None and hasattr(was_resolved, "value"):
                was_resolved.value = True
            if link is not None and hasattr(link, "value"):
                link.value = False
            return 0
        return (0, val, val, True, False)

    def Add3(self, name: str, prop_type: int, value: str, overwrite: int) -> int:
        self.data[name] = (prop_type, value)
        return 0


class FakeExtension:
    def __init__(self, doc: FakeDrawingDoc) -> None:
        self._doc = doc
        self.NeedsRebuild2 = False
        self.cpm = FakeCustomPropertyManager()
        self.selected_items: list[tuple[str, str]] = []
        self.sf_symbols: list[Any] = []
        self.aligned_count = 0

    def SelectByID2(self, name: str, entity_type: str, *args: Any) -> bool:
        self.selected_items.append((name, entity_type))
        return True

    def AlignDimensions(self, align_type: int, space: float) -> bool:
        self.aligned_count += 1
        return True

    def InsertSurfaceFinishSymbol3(self, *args: Any) -> dict[str, Any]:
        rec = {"args": args}
        self.sf_symbols.append(rec)
        return rec

    def InsertGeneralTableAnnotation(self, use_anchor: bool, x: float, y: float, anchor: int, tpl: str, rows: int, cols: int) -> FakeTableAnnotation:
        tbl = FakeTableAnnotation(rows, cols)
        self._doc._current_sheet().tables.append(tbl)
        return tbl

    def CustomPropertyManager(self, config_name: str) -> FakeCustomPropertyManager:
        return self.cpm

    def SaveAs(self, path: str, *args: Any) -> tuple[bool, int, int]:
        Path(path).write_bytes(b"%PDF-1.4 fake drawing export")
        return (True, 0, 0)


class FakeAutoBalloonOptions:
    Layout = 1
    IgnoreMultiple = True
    InsertMagneticLine = True
    Style = 1
    Size = 1
    UpperTextContent = 1
    LeaderAttachmentToFaces = False


class FakeDrawingDoc:
    def __init__(self, title: str = "工程图1") -> None:
        self._title = title
        self._path = ""
        self._sheets: list[FakeSheet] = [FakeSheet("图纸1")]
        self._active_sheet_idx = 0
        self.Extension = FakeExtension(self)
        self.SketchManager = FakeSketchManager()
        self.notes: list[FakeNote] = []
        self.gtols: list[FakeGtol] = []
        self.datum_tags: list[FakeDatumTag] = []
        self._view_counter = 0

    def _current_sheet(self) -> FakeSheet:
        return self._sheets[self._active_sheet_idx]

    def GetType(self) -> int:
        return 3

    def GetTitle(self) -> str:
        return self._title

    def GetPathName(self) -> str:
        return self._path

    def GetSaveFlag(self) -> bool:
        return False

    def ClearSelection2(self, all_flag: bool) -> None:
        self.Extension.selected_items.clear()

    def EditRebuild3(self) -> bool:
        return True

    def ForceRebuild3(self, top_only: bool) -> bool:
        return True

    def ForceRebuild(self) -> None:
        pass

    def FirstFeature(self) -> Any:
        return None

    def GetSheetNames(self) -> list[str]:
        return [s.GetName() for s in self._sheets]

    def GetCurrentSheet(self) -> FakeSheet:
        return self._current_sheet()

    def ActivateSheet(self, name: str) -> bool:
        for idx, s in enumerate(self._sheets):
            if s.GetName() == name:
                self._active_sheet_idx = idx
                return True
        return False

    def SetupSheet5(self, name: str, paper_enum: int, templ_enum: int, s1: float, s2: float, first_angle: bool, tpl: str, w_m: float, h_m: float, prop_view: str, rm_notes: bool) -> bool:
        s = self._current_sheet()
        s.paper_enum = paper_enum
        s.template_enum = templ_enum
        s.scale1 = s1
        s.scale2 = s2
        s.first_angle = first_angle
        s.width_m = w_m
        s.height_m = h_m
        return True

    def NewSheet4(self, name: str, paper_enum: int, templ_enum: int, s1: float, s2: float, first_angle: bool, tpl: str, w_m: float, h_m: float, *rest: Any) -> bool:
        s = FakeSheet(name, w_m, h_m)
        s.paper_enum = paper_enum
        s.scale1 = s1
        s.scale2 = s2
        s.first_angle = first_angle
        self._sheets.append(s)
        return True

    def DeleteSelection(self, confirm: bool) -> bool:
        for name, etype in self.Extension.selected_items:
            if etype == "SHEET":
                self._sheets = [s for s in self._sheets if s.GetName() != name]
                self._active_sheet_idx = 0
                return True
        return False

    def GetFirstView(self) -> Any:
        sheet = self._current_sheet()

        class SheetViewProxy:
            def GetNotes(self_inner) -> list[FakeNote]:
                return list(self.notes)

            def GetDisplayDimensions(self_inner) -> list[Any]:
                return []

            def GetTableAnnotations(self_inner) -> list[FakeTableAnnotation]:
                return list(sheet.tables)

            def GetNextView(self_inner) -> Any:
                return sheet.views[0] if sheet.views else None

        return SheetViewProxy()

    def ActivateView(self, view_name: str) -> bool:
        return True

    def CreateDrawViewFromModelView3(self, model_path: str, view_name: str, x: float, y: float, z: float) -> FakeDrawingView:
        self._view_counter += 1
        label = f"工程视图{self._view_counter}"
        if "iso" in view_name.lower() or "等轴测" in view_name:
            label = f"等轴测视图{self._view_counter}"
        v = FakeDrawingView(label, model_path, x, y, view_type=6)
        self._current_sheet().views.append(v)
        return v

    def CreateUnfoldedViewAt3(self, x: float, y: float, z: float, not_aligned: bool) -> FakeDrawingView:
        self._view_counter += 1
        parent = self._current_sheet().views[0] if self._current_sheet().views else None
        v = FakeDrawingView(
            f"投影视图{self._view_counter}",
            parent.GetReferencedModelName() if parent else "",
            x,
            y,
            view_type=4,
            base_view=parent,
        )
        self._current_sheet().views.append(v)
        return v

    def CreateFlatPatternViewFromModelView3(self, model_path: str, config: str, x: float, y: float, z: float, hide_bend: bool, flip: bool) -> FakeDrawingView:
        self._view_counter += 1
        v = FakeDrawingView(f"展开视图{self._view_counter}", model_path, x, y, view_type=7)
        self._current_sheet().views.append(v)
        return v

    def CreateSectionViewAt5(self, x: float, y: float, z: float, label: str, options: int, excluded: Any, depth: float) -> FakeDrawingView:
        self._view_counter += 1
        parent = self._current_sheet().views[0] if self._current_sheet().views else None
        v = FakeDrawingView(
            f"剖面视图 {label}-{label}",
            parent.GetReferencedModelName() if parent else "",
            x,
            y,
            view_type=2,
            base_view=parent,
        )
        self._current_sheet().views.append(v)
        return v

    def CreateDetailViewAt4(self, x: float, y: float, z: float, style: int, s1: float, s2: float, label: str, *rest: Any) -> FakeDrawingView:
        self._view_counter += 1
        parent = self._current_sheet().views[0] if self._current_sheet().views else None
        v = FakeDrawingView(
            f"局部视图 {label}",
            parent.GetReferencedModelName() if parent else "",
            x,
            y,
            view_type=3,
            base_view=parent,
        )
        v.ScaleRatio = (s1, s2)
        v.ScaleDecimal = s1 / s2
        self._current_sheet().views.append(v)
        return v

    def InsertModelAnnotations3(self, *args: Any) -> list[FakeDisplayDimension]:
        views = self._current_sheet().views
        added: list[FakeDisplayDimension] = []
        if views:
            d1 = FakeDisplayDimension("D1@Boss-Extrude1", 0.100)
            d2 = FakeDisplayDimension("D2@Boss-Extrude1", 0.080)
            views[0].dims.extend([d1, d2])
            added.extend([d1, d2])
        return added

    def InsertCenterLine2(self) -> dict[str, Any]:
        for v in self._current_sheet().views:
            v.centerlines_count += 1
        return {"ok": True}

    def AddDimension2(self, x: float, y: float, z: float) -> FakeDisplayDimension:
        d = FakeDisplayDimension("OverallDim@View", 0.100)
        if self._current_sheet().views:
            self._current_sheet().views[0].dims.append(d)
        return d

    def InsertNote(self, text: str) -> FakeNote:
        note = FakeNote(text)
        self.notes.append(note)
        return note

    def InsertGtol(self) -> FakeGtol:
        g = FakeGtol()
        self.gtols.append(g)
        return g

    def InsertDatumTag2(self) -> FakeDatumTag:
        tag = FakeDatumTag()
        self.datum_tags.append(tag)
        return tag

    def CreateAutoBalloonOptions(self) -> FakeAutoBalloonOptions:
        return FakeAutoBalloonOptions()

    def AutoBalloon5(self, opts: FakeAutoBalloonOptions) -> list[dict[str, Any]]:
        return [{"item": 1}, {"item": 2}]

    def SaveAs3(self, path: str, version: int, options: int) -> int:
        Path(path).write_bytes(b"SLDDRW-FAKE-DATA")
        self._path = path
        self._title = Path(path).name
        return 0

    def SaveBMP(self, path: str, w: int, h: int) -> bool:
        Path(path).write_bytes(b"BM-FAKE-BMP")
        return True

    def ViewZoomtofit2(self) -> None:
        pass


class Fake3DModelDoc:
    def __init__(self, path: str, doc_type: int = 1, bbox_m: tuple[float, ...] = (0.0, 0.0, 0.0, 0.12, 0.08, 0.04)) -> None:
        self._path = path
        self._type = doc_type
        self._bbox = bbox_m
        self.Extension = FakeExtension(FakeDrawingDoc())

    def GetType(self) -> int:
        return self._type

    def GetTitle(self) -> str:
        return Path(self._path).name

    def GetPathName(self) -> str:
        return self._path

    def GetPartBox(self, include_hidden: bool) -> tuple[float, ...]:
        return self._bbox

    def GetBox(self, flag: int) -> tuple[float, ...]:
        return self._bbox

    def GetMassProperties(self) -> tuple[float, ...]:
        return (0.06, 0.04, 0.02, 0.00025, 0.05, 1.96, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)

    def GetMaterialPropertyName2(self, cfg: str) -> tuple[str, str]:
        return ("solidworks materials.sldmat", "AISI 304")


class FakeExportPdfData:
    def __init__(self) -> None:
        self.ViewPdfAfterSaving = True
        self.ExportAs3D = True
        self.sheets_call: tuple[Any, Any] | None = None

    def SetSheets(self, which: int, sheets: Any) -> bool:
        self.sheets_call = (which, sheets)
        return True


class FakeDrawingApp:
    def __init__(self, models_by_path: dict[str, Fake3DModelDoc]) -> None:
        self.ActiveDoc: Any = None
        self._models = models_by_path
        self.docs: list[Any] = []
        self.last_pdf_data: FakeExportPdfData | None = None

    def NewDocument(self, template: str, paper: int, w: float, h: float) -> FakeDrawingDoc:
        doc = FakeDrawingDoc()
        self.ActiveDoc = doc
        self.docs.append(doc)
        return doc

    def GetOpenDocumentByName(self, path: str) -> Any:
        return self._models.get(path)

    def OpenDoc6(self, path: str, doc_type: int, *args: Any) -> Any:
        return self._models.get(path)

    def GetExportFileData(self, file_type: int) -> FakeExportPdfData:
        self.last_pdf_data = FakeExportPdfData()
        return self.last_pdf_data

    def GetDocuments(self) -> list[Any]:
        return list(self.docs)

    def CloseDoc(self, title: str) -> None:
        self.docs = [d for d in self.docs if d.GetTitle() != title]


class DrawingLayoutMathTests(unittest.TestCase):
    def test_choose_paper_and_scale_selects_standard_gb_scales(self) -> None:
        small = choose_paper_and_scale([80.0, 60.0, 30.0], paper_size="auto")
        self.assertIn(small["paper_size"], {"A4", "A3"})
        self.assertGreaterEqual(small["scale_decimal"], 0.5)

        large = choose_paper_and_scale([1200.0, 800.0, 600.0], paper_size="auto", include_bom=True)
        self.assertIn(large["paper_size"], {"A3", "A2", "A1", "A0"})
        self.assertLessEqual(large["scale_decimal"], 0.25)

    def test_compute_sheet_layout_first_vs_third_angle(self) -> None:
        gb = compute_sheet_layout(420.0, 297.0, first_angle=True, paper_size="A3")
        ansi = compute_sheet_layout(420.0, 297.0, first_angle=False, paper_size="A3")
        # GB first-angle puts Top view BELOW Front view
        self.assertLess(gb["top_mm"][1], gb["front_mm"][1])
        # ANSI third-angle puts Top view ABOVE Front view
        self.assertGreater(ansi["top_mm"][1], ansi["front_mm"][1])
        # Notes and isometric coordinates stay inside sheet boundaries
        self.assertGreater(gb["isometric_mm"][1], gb["title_block_zone_mm"][3])


class DrawingExecutorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.tpl_dir = self.root / "templates"
        self.tpl_dir.mkdir()
        self.drw_tpl = self.tpl_dir / "gb_a3.drwdot"
        self.drw_tpl.write_bytes(b"tpl")
        self.bom_tpl = self.tpl_dir / "gb-bom-material.sldbomtbt"
        self.bom_tpl.write_bytes(b"bom")
        self.part_file = self.root / "bracket.SLDPRT"
        self.part_file.write_bytes(b"part")
        self.asm_file = self.root / "gripper.SLDASM"
        self.asm_file.write_bytes(b"asm")

        self.models = {
            str(self.part_file.resolve()): Fake3DModelDoc(str(self.part_file.resolve()), doc_type=1),
            str(self.asm_file.resolve()): Fake3DModelDoc(str(self.asm_file.resolve()), doc_type=2),
        }
        self.app = FakeDrawingApp(self.models)
        self.settings = Settings(
            part_template=self.part_file,
            assembly_template=self.asm_file,
            drawing_template=self.drw_tpl,
            bom_template=self.bom_tpl,
            operation_journal_path=None,
        )
        self.executor = SolidWorksExecutor(self.settings)
        self.executor.session._application = self.app

    def tearDown(self) -> None:
        self.executor.session.close()
        self.tmp.cleanup()

    def test_template_discovery_and_health_check(self) -> None:
        health = self.executor.health_check()
        self.assertTrue(health["drawing_template_exists"])
        self.assertTrue(health["bom_template_exists"])

        catalog = self.executor.list_drawing_templates()
        self.assertTrue(catalog["ok"])
        self.assertIn(str(self.drw_tpl), catalog["drawing_templates"])
        self.assertIn(str(self.bom_tpl), catalog["bom_templates"])
        self.assertEqual(resolve_drawing_template("A3", settings=self.settings), self.drw_tpl)
        self.assertEqual(resolve_bom_template(settings=self.settings), str(self.bom_tpl))

    def test_step_by_step_drawing_workflow_and_token_enforcement(self) -> None:
        created = self.executor.create_drawing(
            "req-create-1",
            paper_size="A3",
            template_path=str(self.drw_tpl),
            projection="first_angle",
            scale_numerator=1.0,
            scale_denominator=2.0,
            sheet_name="主视图页",
        )
        self.assertTrue(created["ok"])
        token = created["document_token"]
        self.assertEqual(created["sheet"]["projection"], "first_angle")

        # Mutating without token must be refused
        with self.assertRaises(SafetyError):
            self.executor.add_drawing_views(
                "req-no-token",
                model_path=str(self.part_file),
                layout_mode="standard_3view_iso",
            )

        # Place 3 views + iso
        views = self.executor.add_drawing_views(
            "req-views-1",
            document_token=token,
            model_path=str(self.part_file),
            layout_mode="standard_3view_iso",
        )
        self.assertEqual(views["created_count"], 4)
        front_name = views["views"][0]["name"]

        # Section view + detail view + view edit
        sec = self.executor.add_section_view(
            "req-sec-1",
            front_name,
            document_token=token,
            cut_orientation="vertical",
            label="A",
        )
        self.assertEqual(sec["label"], "A-A")

        det = self.executor.add_detail_view(
            "req-det-1",
            front_name,
            document_token=token,
            radius_mm=12.0,
            scale_numerator=2.0,
            scale_denominator=1.0,
            label="B",
        )
        self.assertEqual(det["label"], "B")

        edited = self.executor.edit_drawing_view(
            "req-edit-1",
            front_name,
            document_token=token,
            position_mm=[120.0, 200.0],
            display_mode="hidden_lines_visible",
            tangent_edges="phantom",
        )
        self.assertEqual(edited["view"]["display_mode"], "hidden_lines_visible")

        # Model items + overall dims + center marks + tolerance edit
        mi = self.executor.insert_model_items("req-mi-1", document_token=token)
        self.assertEqual(mi["inserted_item_count"], 2)
        self.assertTrue(mi["auto_arranged"])

        marks = self.executor.add_drawing_dimensions_and_marks(
            "req-marks-1",
            document_token=token,
            add_center_marks=True,
            add_centerlines=True,
            add_overall_dimensions=True,
            dimension_updates=[
                {
                    "dimension_name": "D1@Boss-Extrude1",
                    "prefix": "Ø",
                    "tolerance_type": "fit",
                    "hole_fit": "H7",
                }
            ],
        )
        self.assertGreaterEqual(len(marks["overall_dimensions_added"]), 2)
        self.assertEqual(marks["updated_dimensions"][0]["hole_fit"], "H7")

        # Annotations: note preset, surface finish, GD&T, datum tag, title block
        note = self.executor.add_drawing_annotation(
            "req-note-1", "note", document_token=token, preset="machining"
        )
        self.assertIn("GB/T 1804-m", note["text"])

        sf = self.executor.add_drawing_annotation(
            "req-sf-1", "surface_finish", document_token=token, max_roughness="Ra 1.6"
        )
        self.assertEqual(sf["max_roughness"], "Ra 1.6")

        gdt = self.executor.add_drawing_annotation(
            "req-gdt-1",
            "gdt",
            document_token=token,
            gdt_symbol="perpendicularity",
            tolerance_value="0.02",
            datum1="A",
        )
        self.assertEqual(gdt["datums"], ["A"])

        datum = self.executor.add_drawing_annotation(
            "req-datum-1", "datum_tag", document_token=token, datum_label="A"
        )
        self.assertEqual(datum["datum_label"], "A")

        tb = self.executor.add_drawing_annotation(
            "req-tb-1",
            "title_block",
            document_token=token,
            title_block_fields={"drawing_no": "BRK-01", "part_name": "支架"},
        )
        self.assertEqual(tb["properties_written"]["代号"], "BRK-01")
        self.assertIn("kg", tb["properties_written"]["重量"])

        # Tables: general gear parameter table + revision table
        gen = self.executor.insert_drawing_table(
            "req-tbl-gen",
            "general",
            document_token=token,
            title="齿轮参数表",
            headers=["参数", "数值"],
            rows=[["模数 m", "2"], ["齿数 z", "24"]],
        )
        self.assertEqual(gen["table"]["row_count"], 3)

        rev = self.executor.insert_drawing_table("req-tbl-rev", "revision", document_token=token)
        self.assertEqual(rev["table"]["row_count"], 2)

        # Multi-sheet management
        added_sheet = self.executor.manage_sheet(
            "req-sh-add", "add", document_token=token, sheet_name="展开页", paper_size="A4"
        )
        self.assertIn("展开页", added_sheet["sheet_names"])

        del_sheet = self.executor.manage_sheet(
            "req-sh-del", "delete", document_token=token, sheet_name="展开页"
        )
        self.assertNotIn("展开页", del_sheet["sheet_names"])

        # Deleting the last remaining sheet must fail cleanly
        with self.assertRaises((ContractError, SafetyError)):
            self.executor.manage_sheet(
                "req-sh-del-last", "delete", document_token=token, sheet_name="主视图页"
            )

        # Rebind after failed edit recovery
        rebound = self.executor.bind_document(
            "req-rebind",
            title="工程图1",
            acknowledge_partial_changes=True,
        )
        token = rebound["document_token"]

        # Inspect drawing (read-only)
        insp = self.executor.inspect_drawing("req-insp-1")
        self.assertTrue(insp["ok"])
        self.assertGreaterEqual(insp["view_count"], 6)
        self.assertGreaterEqual(insp["table_count"], 2)

        # Batch export PDF + DWG + BMP
        exp = self.executor.export_drawing(
            "req-exp-1",
            str(self.root / "out" / "bracket"),
            formats=["pdf", "dwg", "bmp"],
            document_token=token,
        )
        self.assertEqual(exp["exported_count"], 3)
        self.assertIsNotNone(self.app.last_pdf_data)
        self.assertFalse(self.app.last_pdf_data.ViewPdfAfterSaving)
        self.assertFalse(self.app.last_pdf_data.ExportAs3D)

    def test_one_click_assembly_drawing_with_bom_balloons_and_exports(self) -> None:
        out_drw = self.root / "gripper_pkg" / "gripper.SLDDRW"
        res = self.executor.generate_engineering_drawing(
            "req-oneclick-asm",
            str(out_drw),
            source_model_path=str(self.asm_file),
            paper_size="A3",
            template_path=str(self.drw_tpl),
            bom_template_path=str(self.bom_tpl),
            include_section_view=True,
            include_bom=True,
            include_balloons=True,
            export_formats=["pdf", "dwg", "bmp"],
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["source_document_type"], "assembly")
        self.assertTrue(out_drw.is_file())
        self.assertIn("document_token", res)
        self.assertIsNotNone(res["section_view"])
        self.assertIsNotNone(res["bom"])
        self.assertEqual(res["bom"]["table"]["row_count"], 3)
        self.assertEqual(res["bom"]["balloons"]["balloon_count"], 2)
        self.assertEqual(res["exports"]["exported_count"], 3)
        for item in res["exports"]["exports"]:
            self.assertTrue(Path(item["path"]).is_file())


if __name__ == "__main__":
    unittest.main()
