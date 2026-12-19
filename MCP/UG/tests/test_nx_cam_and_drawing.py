from __future__ import annotations

import ast
import importlib
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

# Ensure test_nx_bridge's fake NXOpen bootstrap can be reused cleanly
import test_nx_bridge  # noqa: F401


class _ScalarBuilder:
    def __init__(self, value=0.0):
        self.Value = value
        self.InheritanceStatus = True
        self.Unit = None


class _FakeSectionBuilder:
    def __init__(self):
        self.sections = []

    @property
    def NumberOfSections(self):
        return len(self.sections)

    def GetSection(self, index):
        return self.sections[index]

    def Delete(self, section):
        self.sections.remove(section)

    def AddByUpperDiameter(self, index, d_low, length, d_up, taper, corner):
        self.sections.insert(
            index,
            {
                "lower_diameter": float(d_low),
                "length": float(length),
                "upper_diameter": float(d_up),
                "taper_angle": float(taper),
                "corner_radius": float(corner),
            },
        )
        return self.sections[index]

    def GetAllParameters(self, section):
        return (
            section["lower_diameter"],
            section["length"],
            section["upper_diameter"],
            section["taper_angle"],
            section["corner_radius"],
        )


class _FakeToolBuilder:
    def __init__(self, tool, kind="mill"):
        self.tool = tool
        self.kind = kind
        self.TlDiameterBuilder = _ScalarBuilder(10.0)
        self.TlFluteLnBuilder = _ScalarBuilder(30.0)
        self.TlHeightBuilder = _ScalarBuilder(75.0)
        self.TlNumFlutesBuilder = _ScalarBuilder(4)
        self.TlNumberBuilder = _ScalarBuilder(1)
        self.TlAdjRegBuilder = _ScalarBuilder(1)
        self.TlCor1RadBuilder = _ScalarBuilder(0.0)
        self.TlPointAngBuilder = _ScalarBuilder(118.0)
        self.TlShankDiaBuilder = _ScalarBuilder(10.0)
        self.HolderSectionBuilder = _FakeSectionBuilder()
        self.ShankSectionBuilder = _FakeSectionBuilder()
        self.committed = False
        self.destroyed = False

    def Commit(self):
        self.committed = True
        self.tool.committed_builder = self
        return self.tool

    def Destroy(self):
        self.destroyed = True


class _FakeGeometrySelection:
    def __init__(self):
        self.items = []

    def Add(self, objs):
        self.items.extend(objs)


class _FakeGeometrySet:
    def __init__(self):
        self.Selection = _FakeGeometrySelection()

    def GetItems(self):
        return list(self.Selection.items)


class _FakeGeometryList:
    def __init__(self):
        self.sets = []

    @property
    def Length(self):
        return len(self.sets)

    def GetContents(self):
        return list(self.sets)

    def Append(self, gset):
        self.sets.append(gset)


class _FakeGeometryProperty:
    def __init__(self):
        self.GeometryList = _FakeGeometryList()

    def CreateGeometrySet(self):
        return _FakeGeometrySet()


class _FakeFeedsBuilder:
    def __init__(self):
        self.SpindleRpmToggle = 0
        self.SpindleRpmBuilder = _ScalarBuilder(0.0)
        self.FeedCutBuilder = _ScalarBuilder(0.0)
        self.FeedApproachBuilder = _ScalarBuilder(0.0)
        self.FeedEngageBuilder = _ScalarBuilder(0.0)
        self.FeedRetractBuilder = _ScalarBuilder(0.0)


class _FakeStepoverBuilder:
    def __init__(self):
        self.StepoverType = "unset"
        self.DistanceBuilder = _ScalarBuilder(0.0)
        self.PercentToolFlatBuilder = _ScalarBuilder(0.0)


class _FakeOperationBuilder:
    def __init__(self, operation):
        self.operation = operation
        self.PartGeometry = _FakeGeometryProperty()
        self.CutAreaGeometry = _FakeGeometryProperty()
        self.WallGeometry = _FakeGeometryProperty()
        self.CheckGeometry = _FakeGeometryProperty()
        self.HoleGeometry = _FakeGeometryProperty()
        self.TopOffset = _ScalarBuilder(0.0)
        self.SafeClearance = _ScalarBuilder(5.0)
        if operation.template_subtype in ("FACE_MILLING_AREA", "PLANAR_MILL"):
            self.DepthPerCut = _ScalarBuilder(0.0)
        self.CutLevel = types.SimpleNamespace(
            GlobalDepthPerCut=_ScalarBuilder(0.0),
            RangeDepth=_ScalarBuilder(0.0),
        )
        self.BndStepover = _FakeStepoverBuilder()
        self.DmareaMillingBuilder = types.SimpleNamespace(
            AmStepoverBuilder=_FakeStepoverBuilder(),
            AmCutPatternBuilder=types.SimpleNamespace(CutPattern=None),
        )
        self.CutPatternBuilder = types.SimpleNamespace(CutPattern=None)
        self.CutParameters = types.SimpleNamespace(
            PartStock=_ScalarBuilder(0.0),
            FloorSameAsPartStock=True,
            FloorStock=_ScalarBuilder(0.0),
            Stepover=_ScalarBuilder(0.0),
            MaxCutDepth=_ScalarBuilder(0.0),
        )
        self.Depth = _ScalarBuilder(0.0)
        self.FeedsBuilder = _FakeFeedsBuilder()
        self.destroyed = False

    def Validate(self):
        return True

    def Commit(self):
        self.operation.last_builder = self
        return self.operation

    def Destroy(self):
        self.destroyed = True


class _FakeCamObject:
    _next_tag = 500

    def __init__(self, name, is_op=False, is_group=True, template_type="", template_subtype=""):
        _FakeCamObject._next_tag += 1
        self.Tag = _FakeCamObject._next_tag
        self.Name = name
        self.UserName = name
        self._is_op = is_op
        self._is_group = is_group
        self.template_type = template_type
        self.template_subtype = template_subtype
        self.use_as_template = False
        self.members = []
        self.path_exists = False
        self.parents = {}
        self.last_builder = None
        self.committed_builder = None

    def GetMembers(self):
        return list(self.members)

    def GetStatus(self):
        return 0 if self.path_exists else 2

    def AskPathExists(self):
        return self.path_exists

    def GetToolpathLength(self):
        return 425.5

    def GetToolpathCuttingLength(self):
        return 360.0

    def GetToolpathTime(self):
        return 3.2

    def GetToolpathCuttingTime(self):
        return 2.7

    def GetParent(self, view):
        return self.parents.get(view)


class _FakeCamGroupCollection:
    def __init__(self, setup):
        self.setup = setup
        self.by_name = {}

    def register(self, obj):
        self.by_name[obj.Name] = obj
        return obj

    def FindObject(self, name):
        if name not in self.by_name:
            raise KeyError(name)
        return self.by_name[name]

    def CreateTool(self, root, template_type, template_subtype, _use_default, name):
        tool = _FakeCamObject(
            name,
            is_op=False,
            is_group=True,
            template_type=template_type,
            template_subtype=template_subtype,
        )
        root.members.append(tool)
        return self.register(tool)

    def CreateMillToolBuilder(self, tool):
        return _FakeToolBuilder(tool, kind="mill")

    def CreateDrillStdToolBuilder(self, tool):
        return _FakeToolBuilder(tool, kind="drill")

    def CreateDrillSpotToolBuilder(self, tool):
        return _FakeToolBuilder(tool, kind="spot_drill")


class _FakeCamOperationCollection:
    def __init__(self, setup):
        self.setup = setup
        self.by_name = {}

    def FindObject(self, name):
        if name not in self.by_name:
            raise KeyError(name)
        return self.by_name[name]

    def Create(
        self,
        program,
        method,
        tool,
        geometry,
        template_type,
        template_subtype,
        _use_default,
        name,
    ):
        op = _FakeCamObject(
            name,
            is_op=True,
            is_group=False,
            template_type=template_type,
            template_subtype=template_subtype,
        )
        op.parents = {
            "program": program,
            "method": method,
            "tool": tool,
            "geometry": geometry,
        }
        program.members.append(op)
        self.by_name[name] = op
        return op

    def CreateBuilder(self, operation):
        return _FakeOperationBuilder(operation)


class _FakeToolpathGenerator:
    def __init__(self, operations):
        self.operations = operations
        self.GenerationType = None
        self.disposed = False

    def Generate(self):
        items = []
        for op in self.operations:
            op.path_exists = True
            items.append(
                types.SimpleNamespace(
                    GetObject=lambda o=op: o,
                    GetResult=lambda: 0,
                    Dispose=lambda: None,
                )
            )
        return items

    def WaitGenerationDone(self):
        pass

    def Dispose(self):
        self.disposed = True


class _FakeCamSetup:
    def __init__(self):
        self.roots = {
            "program": _FakeCamObject("NC_PROGRAM"),
            "method": _FakeCamObject("METHOD_ROOT"),
            "tool": _FakeCamObject("MACHINE_TOOL_ROOT"),
            "geometry": _FakeCamObject("GEOMETRY_ROOT"),
        }
        self.CAMGroupCollection = _FakeCamGroupCollection(self)
        self.CAMOperationCollection = _FakeCamOperationCollection(self)
        for key, group_name in (
            ("program", "MCP_PROGRAM"),
            ("method", "MCP_METHOD"),
            ("geometry", "MCP_WORKPIECE"),
        ):
            grp = _FakeCamObject(group_name)
            self.roots[key].members.append(grp)
            self.CAMGroupCollection.register(grp)

    def GetRoot(self, view):
        return self.roots[view]

    def IsOperation(self, obj):
        return bool(getattr(obj, "_is_op", False))

    def IsGroup(self, obj):
        return bool(getattr(obj, "_is_group", False))

    def GetTemplateStatus(self, obj):
        return (bool(getattr(obj, "use_as_template", False)), False)

    def SetTemplateStatus(self, objs, use_as_template, create_if_parent):
        for obj in objs:
            obj.use_as_template = bool(use_as_template)

    def CreateToolpathGenerateBuilder(self, operations):
        return _FakeToolpathGenerator(operations)

    def Postprocess(self, operations, machine_type, output_path, _units):
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        lines = [
            "%",
            "O1001 (%s)" % machine_type,
            "G90 G17 G40 G49 G80 G54",
            "T01 M06",
            "S6000 M03",
            "G00 X0.000 Y0.000 Z25.000 M08",
        ]
        for idx, op in enumerate(operations, start=1):
            lines.append("(OP %d: %s)" % (idx, op.Name))
            lines.append("G01 X%d.000 Y15.000 Z-2.000 F1200.0" % (idx * 20))
        lines.extend(["G00 Z50.000 M09", "M05", "M30", "%"])
        Path(output_path).write_text("\n".join(lines) + "\n", encoding="utf-8")


# ── Fake Assembly + Drafting harness ─────────────────────────────────────────


class _FakeVertex:
    def __init__(self, x, y, z):
        self.X = float(x)
        self.Y = float(y)
        self.Z = float(z)


class _FakeEdge:
    _next_tag = 2000

    def __init__(self, p0, p1, tag=None):
        _FakeEdge._next_tag += 1
        self.Tag = tag if tag is not None else _FakeEdge._next_tag
        self.JournalIdentifier = "EDGE %s" % self.Tag
        self.SolidEdgeType = types.SimpleNamespace(value=1)
        self._p0 = _FakeVertex(*p0)
        self._p1 = _FakeVertex(*p1)

    def GetVertices(self):
        return (self._p0, self._p1)

    def GetFaces(self):
        return []


class _FakeFace:
    _next_tag = 3000

    def __init__(self, radius=0.0, uf_type=22):
        _FakeFace._next_tag += 1
        self.Tag = _FakeFace._next_tag
        self.JournalIdentifier = "FACE %s" % self.Tag
        self.SolidFaceType = types.SimpleNamespace(value=2)
        self.radius = radius
        self.uf_type = uf_type

    def GetEdges(self):
        return []


class _FakeSolidBody:
    _next_tag = 1500

    def __init__(self, xmin, ymin, zmin, xmax, ymax, zmax, hole_radii=()):
        _FakeSolidBody._next_tag += 1
        self.Tag = _FakeSolidBody._next_tag
        self._edges = [
            _FakeEdge((xmin, ymin, zmin), (xmax, ymin, zmin)),
            _FakeEdge((xmin, ymax, zmax), (xmax, ymax, zmax)),
            _FakeEdge((xmin, ymin, zmin), (xmin, ymin, zmax)),
            _FakeEdge((xmax, ymax, zmin), (xmax, ymax, zmax)),
            _FakeEdge((xmin, ymin, zmin), (xmin, ymax, zmin)),
            _FakeEdge((xmax, ymin, zmax), (xmax, ymax, zmax)),
        ]
        self._faces = [_FakeFace(radius=r, uf_type=16) for r in hole_radii]

    def GetEdges(self):
        return list(self._edges)

    def GetFaces(self):
        return list(self._faces)


class _FakeMatrix3x3:
    def __init__(self):
        self.Xx, self.Xy, self.Xz = 1.0, 0.0, 0.0
        self.Yx, self.Yy, self.Yz = 0.0, 1.0, 0.0
        self.Zx, self.Zy, self.Zz = 0.0, 0.0, 1.0


class _FakeComponent:
    _next_tag = 4000

    def __init__(self, name, proto_leaf, pos, bbox, material="45 Steel", children=None):
        _FakeComponent._next_tag += 1
        self.Tag = _FakeComponent._next_tag
        self.Name = name
        self.DisplayName = name
        self.JournalIdentifier = "COMPONENT %s" % name
        self._pos = _FakeVertex(*pos)
        self._ori = _FakeMatrix3x3()
        self._children = list(children or [])
        self.Attributes = {"MATERIAL": material, "PART_NAME": proto_leaf}
        self._occ_edges = {}
        body = _FakeSolidBody(*bbox)
        self.Prototype = types.SimpleNamespace(
            Leaf=proto_leaf,
            FullPath=r"C:\workspace\%s.prt" % proto_leaf,
            Bodies=[body],
            Attributes={"MATERIAL": material, "PART_NAME": proto_leaf},
        )

    def GetPosition(self):
        return (self._pos, self._ori)

    def GetChildren(self):
        return list(self._children)

    def FindOccurrence(self, proto_edge):
        key = int(proto_edge.Tag)
        if key not in self._occ_edges:
            self._occ_edges[key] = _FakeEdge(
                (proto_edge._p0.X, proto_edge._p0.Y, proto_edge._p0.Z),
                (proto_edge._p1.X, proto_edge._p1.Y, proto_edge._p1.Z),
            )
        return self._occ_edges[key]

    def SetUserAttribute(self, key, _index, value, _option):
        self.Attributes[key] = value


class _FakeExplodedComponent:
    def __init__(self, component):
        self.Tag = component.Tag + 100000
        self.Component = component
        p, o = component.GetPosition()
        self._pos = _FakeVertex(p.X, p.Y, p.Z)
        self._ori = o

    def GetComponent(self):
        return self.Component

    def GetPosition(self):
        return (self._pos, self._ori)

    def GetChildren(self):
        return []


class _FakeExplosion:
    _next_tag = 7000

    def __init__(self, name, components):
        _FakeExplosion._next_tag += 1
        self.Tag = _FakeExplosion._next_tag
        self.Name = name
        self.exploded_components = [_FakeExplodedComponent(c) for c in components]
        self.RootComponent = types.SimpleNamespace(
            Tag=self.Tag + 1,
            GetChildren=lambda: list(self.exploded_components),
        )
        self.shown_on_views = set()
        self.hidden_on_views = set()

    def GetComponents(self):
        return list(self.exploded_components)

    def GetPositioner(self):
        class _Network:
            def __init__(self):
                self.MoveObjectsState = False
                self.NonMovingGroupGrounded = False
                self._group = []
                self._delta = None

            def SetMovingGroup(self, items):
                self._group = list(items)

            def AddMovableObject(self, _item):
                pass

            def BeginDrag(self):
                pass

            def DragByTranslation(self, vec):
                self._delta = vec

            def EndDrag(self):
                pass

            def ApplyToModel(self):
                if self._delta is not None:
                    for item in self._group:
                        item._pos.X += float(self._delta.X)
                        item._pos.Y += float(self._delta.Y)
                        item._pos.Z += float(self._delta.Z)

        return types.SimpleNamespace(
            ClearNetwork=lambda: None,
            BeginMoveComponent=lambda: None,
            EstablishNetwork=lambda: _Network(),
            EndMoveComponent=lambda: None,
        )

    def AutoExplodeAllComponents(self, _use_additional):
        for idx, ec in enumerate(self.exploded_components, start=1):
            ec._pos.Z += 45.0 * idx

    def Show(self, view):
        vname = getattr(view, "JournalIdentifier", None) or getattr(view, "Name", "VIEW")
        self.shown_on_views.add(vname)
        self.hidden_on_views.discard(vname)

    def Hide(self, view):
        vname = getattr(view, "JournalIdentifier", None) or getattr(view, "Name", "VIEW")
        self.hidden_on_views.add(vname)
        self.shown_on_views.discard(vname)

    def Delete(self):
        pass


class _FakeExplosionCollection:
    def __init__(self, all_components_fn):
        self._all_components_fn = all_components_fn
        self.items = []

    def __iter__(self):
        return iter(self.items)

    def Create(self, name):
        exp = _FakeExplosion(name, self._all_components_fn())
        self.items.append(exp)
        return exp

    def FindObject(self, name):
        for item in self.items:
            if item.Name == name:
                return item
        raise KeyError(name)


class _FakeDraftingView:
    _next_tag = 8000

    def __init__(self, name, position, scale=1.0, model_view="Front"):
        _FakeDraftingView._next_tag += 1
        self.Tag = _FakeDraftingView._next_tag
        self.Name = name
        self.JournalIdentifier = "VIEW_%s_%d" % (name, self.Tag)
        self.Origin = _FakeVertex(*position)
        self.Scale = float(scale)
        self.ModelViewName = model_view

    def SetName(self, name):
        self.Name = name


class _FakeSheetDraftingViews:
    def __init__(self, sheet):
        self.sheet = sheet

    def CreateBaseView(self, modeling_view, point, scale, _flag):
        v = _FakeDraftingView(
            getattr(modeling_view, "Name", "Base"),
            [point.X, point.Y, point.Z],
            scale=scale,
            model_view=getattr(modeling_view, "Name", "Front"),
        )
        self.sheet.views.append(v)
        return v

    def CreateProjectedView(self, parent, point):
        v = _FakeDraftingView(
            "PROJ",
            [point.X, point.Y, point.Z],
            scale=parent.Scale,
            model_view="Projected",
        )
        self.sheet.views.append(v)
        return v

    def CreateSectionView(self, parent, point, orientation, _offset, label):
        v = _FakeDraftingView(
            "SECTION_%s_%s" % (label, label),
            [point.X, point.Y, point.Z],
            scale=parent.Scale,
            model_view="Section_%s" % orientation,
        )
        self.sheet.views.append(v)
        return v

    def CreateDetailView(self, _parent, _center, _radius, scale, point, label):
        v = _FakeDraftingView(
            "DETAIL_%s" % label,
            [point.X, point.Y, point.Z],
            scale=scale,
            model_view="Detail",
        )
        self.sheet.views.append(v)
        return v


class _FakeDrawingSheet:
    _SIZE_MAP = {
        "A4": (297.0, 210.0),
        "A3": (420.0, 297.0),
        "A2": (594.0, 420.0),
        "A1": (841.0, 594.0),
        "A0": (1189.0, 841.0),
    }

    def __init__(self, name, size_key, num, den, projection):
        self.Tag = 9100
        self.Name = name
        self.JournalIdentifier = "SHEET_%s" % name
        w, h = self._SIZE_MAP.get(size_key, (420.0, 297.0))
        self.Length = w
        self.Height = h
        self.Scale = float(num) / float(den)
        self.Projection = projection
        self.views = []
        self.SheetDraftingViews = _FakeSheetDraftingViews(self)

    def Open(self):
        pass

    def GetDraftingViews(self):
        return list(self.views)


class _FakeDrawingSheetsCollection:
    def __init__(self):
        self.items = []
        self.CurrentDrawingSheet = None

    def __iter__(self):
        return iter(self.items)

    def InsertSheet(self, name, size_enum, num, den, projection):
        sheet = _FakeDrawingSheet(name, size_enum, num, den, projection)
        self.items.append(sheet)
        self.CurrentDrawingSheet = sheet
        return sheet

    def RefreshCurrentSheet(self):
        pass


class _FakeNote:
    _next_id = 1

    def __init__(self, lines, origin):
        _FakeNote._next_id += 1
        self.Name = "NOTE_%d" % _FakeNote._next_id
        self.JournalIdentifier = "JOURNAL_NOTE_%d" % _FakeNote._next_id
        self._lines = list(lines)
        self.AnnotationOrigin = origin

    def SetName(self, name):
        self.Name = name

    def GetText(self):
        return list(self._lines)


class _FakeIdSymbol:
    _next_id = 1

    def __init__(self, upper_text, lower_text, origin, leader_targets):
        _FakeIdSymbol._next_id += 1
        self.Name = "BALLOON_%d" % _FakeIdSymbol._next_id
        self.JournalIdentifier = "JOURNAL_BALLOON_%d" % _FakeIdSymbol._next_id
        self.UpperText = upper_text
        self.LowerText = lower_text
        self.AnnotationOrigin = origin
        self.leader_targets = list(leader_targets)

    def SetName(self, name):
        self.Name = name


class _FakeIdSymbolBuilder:
    def __init__(self, collection):
        self._collection = collection
        self.Type = "Circle"
        self.UpperText = ""
        self.LowerText = ""
        self.Size = 8.0
        self.Origin = types.SimpleNamespace(OriginPoint=_FakeVertex(0, 0, 0))
        self._leaders = []
        self.Leader = types.SimpleNamespace(
            Leaders=types.SimpleNamespace(Append=lambda ld: self._leaders.append(ld))
        )

    def Commit(self):
        sym = _FakeIdSymbol(
            self.UpperText,
            self.LowerText,
            self.Origin.OriginPoint,
            self._leaders,
        )
        self._collection.items.append(sym)
        return sym

    def Destroy(self):
        pass


class _FakeDimension:
    _next_id = 1

    def __init__(self, dim_data, origin, kind):
        _FakeDimension._next_id += 1
        self.Name = "DIM_%d" % _FakeDimension._next_id
        self.JournalIdentifier = "JOURNAL_DIM_%d" % _FakeDimension._next_id
        self.AnnotationOrigin = origin
        self.kind = kind
        self.before_text = []
        self.after_text = []
        p1 = dim_data.assocs[1][0].PickPoint
        p2 = dim_data.assocs[2][0].PickPoint
        if kind == "horizontal":
            self.ComputedSize = abs(p2.X - p1.X) or abs(p2.Y - p1.Y) or 100.0
        elif kind == "vertical":
            self.ComputedSize = abs(p2.Z - p1.Z) or abs(p2.Y - p1.Y) or 60.0
        else:
            self.ComputedSize = (
                (p2.X - p1.X) ** 2 + (p2.Y - p1.Y) ** 2 + (p2.Z - p1.Z) ** 2
            ) ** 0.5

    def SetName(self, name):
        self.Name = name

    def GetAppendedText(self):
        dim = self
        return types.SimpleNamespace(
            SetBeforeText=lambda lines: setattr(dim, "before_text", list(lines)),
            SetAfterText=lambda lines: setattr(dim, "after_text", list(lines)),
        )

    def SetAppendedText(self, _app):
        pass


class _FakeAssemblyPart:
    def __init__(self):
        self.Tag = 99
        self.Leaf = "GEARBOX_ASM"
        self.FullPath = r"C:\workspace\GEARBOX_ASM.prt"
        self.IsModified = False
        self.Bodies = []
        self.Notes = []
        class _DimensionsCollection:
            def __init__(self, owner):
                self._items = []
                self.CreateHorizontalDimension = owner._make_dim("horizontal")
                self.CreateVerticalDimension = owner._make_dim("vertical")
                self.CreateParallelDimension = owner._make_dim("point_to_point")
                self.CreatePerpendicularDimension = owner._make_dim("perpendicular")

            def __iter__(self):
                return iter(self._items)

        self.Dimensions = _DimensionsCollection(self)

        housing = _FakeComponent(
            "LOWER_HOUSING", "RB_01_LOWER_HOUSING", (0.0, 0.0, 0.0), (-120, -70, -60, 120, 70, 0), "HT200"
        )
        cover = _FakeComponent(
            "UPPER_COVER", "RB_02_UPPER_COVER", (0.0, 0.0, 0.0), (-120, -70, 0, 120, 70, 55), "HT200"
        )
        shaft1 = _FakeComponent(
            "INPUT_SHAFT", "RB_10_INPUT_SHAFT", (-50.0, 0.0, 0.0), (-15, -90, -15, 15, 90, 15), "40Cr"
        )
        shaft2 = _FakeComponent(
            "OUTPUT_SHAFT", "RB_12_OUTPUT_SHAFT", (75.0, 0.0, 0.0), (-20, -90, -20, 20, 90, 20), "40Cr"
        )
        cap_l = _FakeComponent(
            "END_CAP_LEFT", "RB_30_END_CAP", (-50.0, -92.0, 0.0), (-28, -8, -28, 28, 0, 28), "Q235"
        )
        cap_r = _FakeComponent(
            "END_CAP_RIGHT", "RB_30_END_CAP", (75.0, -92.0, 0.0), (-28, -8, -28, 28, 0, 28), "Q235"
        )
        self._components = [housing, cover, shaft1, shaft2, cap_l, cap_r]
        root = types.SimpleNamespace(
            Tag=4000,
            Name="ROOT",
            GetChildren=lambda: list(self._components),
        )
        self.ComponentAssembly = types.SimpleNamespace(
            RootComponent=root,
            Explosions=_FakeExplosionCollection(lambda: list(self._components)),
        )
        self.DrawingSheets = _FakeDrawingSheetsCollection()
        self.DraftingViews = types.SimpleNamespace(UpdateViews=lambda _views: None)

        views_by_name = {
            name: types.SimpleNamespace(Name=name, Fit=lambda: None)
            for name in ("Front", "Top", "Right", "Left", "Isometric", "Trimetric")
        }
        self.ModelingViews = types.SimpleNamespace(
            WorkView=views_by_name["Isometric"],
            FindObject=lambda name: views_by_name[name],
        )

        class _IdSymbolsCollection:
            def __init__(self):
                self.items = []

            def __iter__(self):
                return iter(self.items)

            def CreateIdSymbolBuilder(self, _null):
                return _FakeIdSymbolBuilder(self)

        id_symbols = _IdSymbolsCollection()

        part_ref = self

        class _NoteBuilder:
            def __init__(self):
                self._lines = []
                self.Text = types.SimpleNamespace(
                    TextBlock=types.SimpleNamespace(
                        SetText=lambda lines: setattr(self, "_lines", list(lines))
                    )
                )
                self.Origin = types.SimpleNamespace(
                    OriginPoint=_FakeVertex(0, 0, 0), Anchor=None
                )

            def Commit(self):
                n = _FakeNote(self._lines, self.Origin.OriginPoint)
                part_ref.Notes.append(n)
                return n

            def Destroy(self):
                pass

        class _DimData:
            def __init__(self):
                self.assocs = {}

            def SetAssociativity(self, idx, items):
                self.assocs[idx] = list(items)

            def Dispose(self):
                pass

        class _Assoc:
            def __init__(self):
                self.FirstObject = None
                self.SecondObject = None
                self.ObjectView = None
                self.PickPoint = _FakeVertex(0, 0, 0)
                self.PointOption = None
                self.LineOption = None

            def Dispose(self):
                pass

        class _LeaderData:
            def __init__(self):
                self.target = None
                self.Leader = types.SimpleNamespace(
                    SetValue=lambda obj, view, pt: setattr(
                        self, "target", (obj, view, pt)
                    )
                )

        self.Annotations = types.SimpleNamespace(
            IdSymbols=id_symbols,
            CreateDraftingNoteBuilder=lambda _null: _NoteBuilder(),
            NewDimensionData=lambda: _DimData(),
            NewAssociativity=lambda: _Assoc(),
            CreateLeaderData=lambda: _LeaderData(),
        )

        class _PdfBuilder:
            def __init__(self):
                self.Scale = 1.0
                self.Filename = ""
                self.sheets = []
                self.SourceBuilder = types.SimpleNamespace(
                    SetSheets=lambda s: setattr(self, "sheets", list(s))
                )

            def Assign(self):
                self.assigned = True

            def Commit(self):
                os.makedirs(os.path.dirname(self.Filename), exist_ok=True)
                Path(self.Filename).write_bytes(
                    b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
                )

            def Destroy(self):
                pass

        self.PlotManager = types.SimpleNamespace(
            CreatePrintPdfbuilder=lambda: _PdfBuilder()
        )

    def _make_dim(self, kind):
        def _create(dim_data, point):
            d = _FakeDimension(dim_data, point, kind)
            self.Dimensions._items.append(d)
            return d

        return _create

    def Save(self, *_args):
        return test_nx_bridge.FakeSaveStatus()


class NXCamAndAssemblyDrawingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.session = test_nx_bridge.install_fake_nxopen()
        sys.modules["NXOpen"].Vector3d = lambda x, y, z: types.SimpleNamespace(
            X=float(x), Y=float(y), Z=float(z)
        )

        # Install NXOpen.CAM, NXOpen.Drawings, and NXOpen.Annotations fake submodules
        cam_mod = types.ModuleType("NXOpen.CAM")
        cam_mod.CAMSetup = types.SimpleNamespace(
            View=types.SimpleNamespace(
                ProgramOrder="program",
                MachineMethod="method",
                MachineTool="tool",
                Geometry="geometry",
            ),
            OutputUnits=types.SimpleNamespace(Metric="metric", Inch="inch"),
        )
        cam_mod.CAMSession = types.SimpleNamespace(
            ObjectSubtype=types.SimpleNamespace(Operation="op", Tool="tool")
        )
        cam_mod.NCGroupCollection = types.SimpleNamespace(
            UseDefaultName=types.SimpleNamespace(FalseValue=False)
        )
        cam_mod.OperationCollection = types.SimpleNamespace(
            UseDefaultName=types.SimpleNamespace(FalseValue=False)
        )
        cam_mod.FeedRateUnit = types.SimpleNamespace(PerMinute="mmpm")
        cam_mod.StepoverBuilder = types.SimpleNamespace(
            StepoverTypes=types.SimpleNamespace(
                Constant="constant",
                PercentToolFlat="percent_flat",
                PercentToolDiameter="percent_dia",
            )
        )
        cam_mod.CutPatternBuilder = types.SimpleNamespace(
            Types=types.SimpleNamespace(
                FollowPart="follow_part",
                FollowPeriphery="follow_periphery",
                Zig="zig",
                ZigZag="zig_zag",
                Profile="profile",
            )
        )
        cam_mod.ToolpathGenerateBuilder = types.SimpleNamespace(
            Types=types.SimpleNamespace(Foreground="foreground")
        )
        sys.modules["NXOpen.CAM"] = cam_mod
        sys.modules["NXOpen"].CAM = cam_mod

        drawings_mod = types.ModuleType("NXOpen.Drawings")
        drawings_mod.DrawingSheet = types.SimpleNamespace(
            StandardSheetSize=types.SimpleNamespace(
                A0="A0", A1="A1", A2="A2", A3="A3", A4="A4"
            ),
            ProjectionAngleType=types.SimpleNamespace(
                FirstAngle="first", ThirdAngle="third"
            ),
        )
        drawings_mod.BaseView = types.SimpleNamespace(Null=None)
        drawings_mod.SectionView = types.SimpleNamespace(Null=None)
        drawings_mod.DetailView = types.SimpleNamespace(Null=None)
        sys.modules["NXOpen.Drawings"] = drawings_mod
        sys.modules["NXOpen"].Drawings = drawings_mod

        ann_mod = types.ModuleType("NXOpen.Annotations")
        ann_mod.SimpleDraftingAid = types.SimpleNamespace(Null=None)
        ann_mod.OriginBuilder = types.SimpleNamespace(
            AlignmentPosition=types.SimpleNamespace(TopLeft="top_left")
        )
        ann_mod.AssociativityPointOption = types.SimpleNamespace(OnCurve="on_curve")
        ann_mod.AssociativityLineOption = types.SimpleNamespace(NotSet="not_set")
        ann_mod.IdSymbol = types.SimpleNamespace(Null=None)
        ann_mod.IdSymbolBuilder = types.SimpleNamespace(
            SymbolTypes=types.SimpleNamespace(
                Circle="circle", DividedCircle="divided_circle"
            )
        )
        sys.modules["NXOpen.Annotations"] = ann_mod
        sys.modules["NXOpen"].Annotations = ann_mod

        cls.session.IsCamSessionInitialized = lambda: True
        cls.session.UpdateManager = types.SimpleNamespace(DoUpdate=lambda _mark: 0)
        templates = {
            ("mill_planar", "op"): ["FACE_MILLING_AREA", "PLANAR_MILL"],
            ("mill_planar", "tool"): ["MILL", "BALL_MILL", "FACE_MILL", "CHAMFER_MILL"],
            ("mill_contour", "op"): ["CAVITY_MILL", "FIXED_CONTOUR", "ZLEVEL_PROFILE"],
            ("mill_contour", "tool"): ["MILL", "BALL_MILL"],
            ("hole_making", "op"): ["DRILLING", "DEEP_HOLE_DRILLING"],
            ("hole_making", "tool"): ["STD_DRILL", "SPOT_DRILL"],
        }
        cls.session.CAMSession = types.SimpleNamespace(
            GetTemplateTypes=lambda: ["mill_planar", "mill_contour", "hole_making"],
            GetTemplateSubtypes=lambda t_type, sub: templates.get((t_type, sub), []),
        )

        sys.modules.pop("nx_cam_toolpath", None)
        sys.modules.pop("nx_assembly_drawing", None)
        sys.modules.pop("nx_remote_ops", None)
        cls.remote_ops = importlib.import_module("nx_remote_ops")

    def setUp(self):
        self.part = _FakeAssemblyPart()
        self.part.CAMSetup = _FakeCamSetup()
        self.part.Bodies = [_FakeSolidBody(0, 0, 0, 100, 60, 25, hole_radii=(4.0, 4.0))]
        self.session.Parts.Work = self.part
        self.session.Parts.Display = self.part

    def _call(self, method: str, params: dict | None = None) -> dict:
        raw = self.remote_ops.handle(
            json.dumps({"id": "req-1", "method": method, "params": params or {}})
        )
        envelope = json.loads(raw)
        if not envelope["ok"]:
            raise AssertionError(
                f"{method} failed: {envelope['error']['message']}\n{envelope['error']['traceback']}"
            )
        return envelope["result"]

    def test_server_and_remote_ops_register_all_r9b_tools(self):
        expected_new_tools = {
            "create_cam_cutting_tool",
            "create_cam_standard_operation",
            "list_cam_postprocessors",
            "inspect_cam_nc_output",
            "activate_exploded_view",
            "create_base_drawing_view",
            "place_exploded_drawing_view",
            "create_section_drawing_view",
            "create_detail_drawing_view",
            "create_drawing_parts_list",
            "create_drawing_auto_balloons",
            "create_assembly_drawing_dimensions",
            "inspect_drawing_sheet",
            "export_drawing_pdf",
            "generate_assembly_engineering_drawing",
        }
        for name in expected_new_tools:
            self.assertIn(name, self.remote_ops._OPS)

        server_source = (
            Path(__file__).resolve().parents[1] / "server.py"
        ).read_text(encoding="utf-8")
        tree = ast.parse(server_source)
        mcp_funcs = {
            node.name
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and any("mcp.tool" in ast.unparse(dec) for dec in node.decorator_list)
        }
        for name in expected_new_tools:
            self.assertIn(name, mcp_funcs)

    def test_cam_cutting_tools_support_end_mill_ball_mill_bull_nose_and_drill(self):
        end_mill = self._call(
            "create_cam_cutting_tool",
            {
                "name": "T01_D12_ROUGH",
                "tool_type": "end_mill",
                "diameter": 12.0,
                "flute_length": 36.0,
                "overall_length": 80.0,
                "tool_number": 1,
            },
        )
        self.assertTrue(end_mill["ok"])
        self.assertEqual("end_mill", end_mill["tool_type"])
        self.assertEqual(0.0, end_mill["corner_radius"])

        ball_mill = self._call(
            "create_cam_cutting_tool",
            {
                "name": "T02_D6_FINISH",
                "tool_type": "ball_mill",
                "diameter": 6.0,
                "flute_length": 18.0,
                "overall_length": 60.0,
                "tool_number": 2,
            },
        )
        self.assertEqual("ball_mill", ball_mill["tool_type"])
        self.assertEqual("BALL_MILL", ball_mill["resolved_template_subtype"])
        self.assertAlmostEqual(3.0, ball_mill["corner_radius"])

        bull_nose = self._call(
            "create_cam_cutting_tool",
            {
                "name": "T03_D10_R1",
                "tool_type": "bull_nose",
                "diameter": 10.0,
                "corner_radius": 1.0,
                "tool_number": 3,
            },
        )
        self.assertAlmostEqual(1.0, bull_nose["corner_radius"])

        drill = self._call(
            "create_cam_cutting_tool",
            {
                "name": "T04_D8_DRILL",
                "tool_type": "drill",
                "diameter": 8.0,
                "flute_length": 40.0,
                "overall_length": 85.0,
                "tip_angle_deg": 118.0,
                "tool_number": 4,
            },
        )
        self.assertEqual("drill", drill["tool_type"])
        self.assertEqual("CreateDrillStdToolBuilder", drill["builder_factory"])
        self.assertAlmostEqual(118.0, drill["tip_angle_deg"])

        # Invalid ball mill corner radius is rejected
        bad_raw = self.remote_ops.handle(
            json.dumps(
                {
                    "id": "bad-ball",
                    "method": "create_cam_cutting_tool",
                    "params": {
                        "name": "T99_BAD",
                        "tool_type": "ball_mill",
                        "diameter": 8.0,
                        "corner_radius": 1.5,
                    },
                }
            )
        )
        self.assertFalse(json.loads(bad_raw)["ok"])

    def test_cam_standard_operations_generate_and_postprocess_to_nc_gcode(self):
        for tname, ttype, dia, tnum in (
            ("T01_END_MILL", "end_mill", 12.0, 1),
            ("T02_BALL_MILL", "ball_mill", 6.0, 2),
            ("T03_DRILL", "drill", 8.0, 3),
        ):
            self._call(
                "create_cam_cutting_tool",
                {"name": tname, "tool_type": ttype, "diameter": dia, "tool_number": tnum},
            )

        # Mock _topology_records so auto_detect_holes finds the two D8 cylindrical holes
        orig_topo = self.remote_ops._topology_records
        self.remote_ops._topology_records = lambda body: (
            [
                {"index": 0, "uf_type": 16, "radius": 4.0},
                {"index": 1, "uf_type": 16, "radius": 4.0},
            ],
            [],
        )
        try:
            planar = self._call(
                "create_cam_standard_operation",
                {
                    "name": "OP10_FACE_TOP",
                    "operation_type": "planar_mill",
                    "tool_name": "T01_END_MILL",
                    "part_body_indices": [0],
                    "depth_per_cut": 1.5,
                    "stepover_mm": 7.5,
                    "spindle_rpm": 4500,
                    "cut_feed": 1000,
                },
            )
            self.assertEqual("FACE_MILLING_AREA", planar["resolved_template_subtype"])
            self.assertAlmostEqual(7.5, planar["parameters"]["stepover_mm"])

            cavity = self._call(
                "create_cam_standard_operation",
                {
                    "name": "OP20_CAVITY_ROUGH",
                    "operation_type": "cavity_mill",
                    "tool_name": "T01_END_MILL",
                    "part_body_indices": [0],
                    "depth_per_cut": 2.0,
                    "stepover_percent": 50.0,
                    "cut_pattern": "follow_part",
                    "part_stock": 0.3,
                    "floor_stock": 0.2,
                    "spindle_rpm": 6000,
                    "cut_feed": 1200,
                    "engage_feed": 400,
                },
            )
            self.assertEqual("CAVITY_MILL", cavity["resolved_template_subtype"])
            self.assertAlmostEqual(2.0, cavity["parameters"]["depth_per_cut"])
            self.assertAlmostEqual(50.0, cavity["parameters"]["stepover_percent"])
            self.assertAlmostEqual(0.3, cavity["parameters"]["part_stock"])
            self.assertAlmostEqual(0.2, cavity["parameters"]["floor_stock"])

            contour = self._call(
                "create_cam_standard_operation",
                {
                    "name": "OP30_FIXED_CONTOUR_FINISH",
                    "operation_type": "fixed_contour",
                    "tool_name": "T02_BALL_MILL",
                    "part_body_indices": [0],
                    "stepover_percent": 15.0,
                    "part_stock": 0.0,
                    "spindle_rpm": 8000,
                    "cut_feed": 900,
                },
            )
            self.assertEqual("FIXED_CONTOUR", contour["resolved_template_subtype"])

            drilling = self._call(
                "create_cam_standard_operation",
                {
                    "name": "OP40_PECK_DRILL",
                    "operation_type": "drilling",
                    "tool_name": "T03_DRILL",
                    "auto_detect_holes": True,
                    "hole_diameter": 8.0,
                    "peck_depth": 3.0,
                    "total_depth": 25.0,
                    "spindle_rpm": 2200,
                    "cut_feed": 240,
                    "generate_toolpath": True,
                },
            )
            self.assertEqual("DEEP_HOLE_DRILLING", drilling["resolved_template_subtype"])
            self.assertEqual(2, drilling["detected_hole_count"])
            self.assertTrue(drilling["toolpath_generated"])
        finally:
            self.remote_ops._topology_records = orig_topo

        gen = self._call("generate_cam_toolpath", {})
        self.assertTrue(gen["ok"])
        self.assertEqual(4, gen["generated_count"])

        inspected = self._call("inspect_cam_operations", {})
        self.assertTrue(inspected["all_have_toolpaths"])
        self.assertEqual(4, inspected["operation_count"])

        with tempfile.TemporaryDirectory() as tmp_dir:
            orig_ws = self.remote_ops.WORKSPACE
            orig_post_env = os.environ.get("NX_MCP_ENABLE_POSTPROCESS")
            orig_post_dir = os.environ.get("UGII_CAM_POST_DIR")
            try:
                self.remote_ops.WORKSPACE = tmp_dir
                post_reg = Path(tmp_dir) / "template_post.dat"
                post_reg.write_text(
                    "# NX Post Registry\nMILL_3_AXIS,${UGII_CAM_POST_DIR}mill3ax.tcl,${UGII_CAM_POST_DIR}mill3ax.def\nFANUC_30I,fanuc.tcl,fanuc.def\n",
                    encoding="utf-8",
                )
                os.environ["UGII_CAM_POST_DIR"] = tmp_dir
                os.environ["NX_MCP_ENABLE_POSTPROCESS"] = "1"

                posts = self._call("list_cam_postprocessors", {})
                self.assertEqual(2, posts["postprocessor_count"])
                self.assertEqual("MILL_3_AXIS", posts["postprocessors"][0]["machine_type"])
                self.assertTrue(posts["postprocess_enabled"])

                nc_res = self._call(
                    "postprocess_cam_program_locked",
                    {
                        "file_name": "gearbox_housing_op10_40.nc",
                        "machine_type": "MILL_3_AXIS",
                        "confirmation": self.remote_ops._CAM_POST_CONFIRMATION,
                    },
                )
                self.assertTrue(nc_res["ok"])
                self.assertTrue(nc_res["gcode_summary"]["has_program_end"])
                self.assertIn("G54", nc_res["gcode_summary"]["g_codes"])
                self.assertIn("M30", nc_res["gcode_summary"]["m_codes"])

                audit_nc = self._call(
                    "inspect_cam_nc_output",
                    {"file_name": "gearbox_housing_op10_40.nc"},
                )
                self.assertTrue(audit_nc["ok"])
                self.assertEqual(4, audit_nc["summary"]["cutting_move_words"])
                self.assertEqual(-2.0, audit_nc["summary"]["axis_bounds"]["Z"]["min"])
            finally:
                self.remote_ops.WORKSPACE = orig_ws
                if orig_post_env is None:
                    os.environ.pop("NX_MCP_ENABLE_POSTPROCESS", None)
                else:
                    os.environ["NX_MCP_ENABLE_POSTPROCESS"] = orig_post_env
                if orig_post_dir is None:
                    os.environ.pop("UGII_CAM_POST_DIR", None)
                else:
                    os.environ["UGII_CAM_POST_DIR"] = orig_post_dir

    def test_complex_assembly_engineering_drawing_end_to_end_pipeline(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            orig_ws = self.remote_ops.WORKSPACE
            self.remote_ops.WORKSPACE = tmp_dir
            try:
                drawing = self._call(
                    "generate_assembly_engineering_drawing",
                    {
                        "sheet_name": "GEARBOX_ASM_SHT1",
                        "size": "auto",
                        "scale": "auto",
                        "projection": "first",
                        "include_orthographic": True,
                        "include_isometric": True,
                        "include_exploded_view": True,
                        "explosion_name": "SERVICE_EXPLOSION",
                        "explosion_moves": [
                            {
                                "name": "lift_cover",
                                "component_ids": ["UPPER_COVER"],
                                "direction": [0, 0, 1],
                                "distance": 110.0,
                            },
                            {
                                "name": "pull_caps",
                                "component_ids": ["END_CAP_LEFT", "END_CAP_RIGHT"],
                                "direction": [0, -1, 0],
                                "distance": 75.0,
                            },
                        ],
                        "include_section_view": True,
                        "section_spec": {"orientation": "vertical", "section_label": "A"},
                        "include_detail_view": True,
                        "detail_spec": {"radius_mm": 15.0, "detail_label": "B"},
                        "include_parts_list": True,
                        "include_auto_balloons": True,
                        "balloon_include_quantity": True,
                        "include_overall_dimensions": True,
                        "fit_dimensions": [
                            {
                                "name": "SHAFT_CENTER_DIST",
                                "first_component_id": "INPUT_SHAFT",
                                "second_component_id": "OUTPUT_SHAFT",
                                "measurement": "horizontal",
                                "fit_tolerance": "+/-0.02",
                            },
                            {
                                "name": "INPUT_BEARING_FIT",
                                "first_component_id": "INPUT_SHAFT",
                                "measurement": "vertical",
                                "prefix": "D",
                                "fit_tolerance": "H7/g6",
                            },
                        ],
                        "title_block": {
                            "title": "Two-Stage Spur Gearbox",
                            "drawing_no": "GBX-2026-001",
                            "designer": "EngiAxis",
                        },
                        "technical_notes": [
                            "1. Unspecified tolerances per GB/T 1804-m.",
                            "2. Gear backlash 0.15-0.22 mm after assembly.",
                        ],
                        "export_pdf_file": "gearbox_assembly_drawing.pdf",
                    },
                )
            finally:
                self.remote_ops.WORKSPACE = orig_ws

            self.assertTrue(drawing["ok"])
            self.assertTrue(drawing["is_assembly"])
            self.assertIn(drawing["layout_plan"]["size"], ("A3", "A2", "A1", "A0"))

            # Verify orthographic + iso + section + detail + exploded views were created
            for v_key in ("front", "top", "side", "section", "detail", "isometric", "exploded"):
                self.assertIn(v_key, drawing["views"])

            # Verify explosion is active on the exploded view and hidden on orthographic views
            exp_obj = self.part.ComponentAssembly.Explosions.FindObject("SERVICE_EXPLOSION")
            self.assertIn(
                drawing["views"]["exploded"]["view_journal_id"],
                exp_obj.shown_on_views,
            )
            self.assertIn(
                drawing["views"]["front"]["view_journal_id"],
                exp_obj.hidden_on_views,
            )

            # Verify BOM Parts List groups duplicate RB_30_END_CAP (6 occurrences -> 5 unique items)
            plist = drawing["parts_list"]
            self.assertEqual(5, plist["item_count"])
            self.assertEqual(6, plist["total_component_quantity"])
            end_cap_item = next(
                item for item in plist["bom_items"] if item["part_no"] == "RB_30_END_CAP"
            )
            self.assertEqual(2, end_cap_item["quantity"])

            # Verify Auto Balloons match BOM items 1..5 and are collision-free
            balloons = drawing["auto_balloons"]
            self.assertEqual(5, balloons["balloon_count"])
            self.assertTrue(balloons["collision_free"])

            # Verify Overall Dimensions (L, H, W) + 2 Key Fit Dimensions
            dims = drawing["dimensions"]
            self.assertEqual(3, dims["overall_dimension_count"])
            self.assertEqual(2, dims["fit_dimension_count"])
            self.assertEqual("H7/g6", dims["fit_dimensions"][1]["fit_tolerance"])

            # Verify sheet layout collision audit & PDF export
            self.assertTrue(drawing["inspection"]["layout_audit"]["collision_free"])
            self.assertTrue(drawing["pdf_export"]["pdf_header_valid"])

    def test_step_by_step_exploded_views_third_angle_and_dense_balloon_anti_overlap(self):
        created_exp = self._call(
            "create_exploded_view",
            {"name": "MANUAL_EXP", "replace_existing": True, "show": False, "save": False},
        )
        self.assertTrue(created_exp["ok"])

        shown = self._call(
            "activate_exploded_view",
            {"explosion_name": "MANUAL_EXP", "action": "show"},
        )
        self.assertEqual("show", shown["action"])
        self.assertGreater(shown["moved_component_count"], 0)

        hidden = self._call(
            "activate_exploded_view",
            {"explosion_name": "MANUAL_EXP", "action": "hide"},
        )
        self.assertEqual("hide", hidden["action"])

        self._call(
            "create_drawing_sheet",
            {
                "name": "STEP_BY_STEP_A2",
                "size": "A2",
                "scale_numerator": 1.0,
                "scale_denominator": 2.0,
                "projection": "third",
                "create_base_view": False,
            },
        )
        front = self._call(
            "create_base_drawing_view",
            {
                "model_view": "Front",
                "view_position": [130.0, 140.0, 0.0],
                "scale": 0.5,
                "view_name": "FRONT_V",
            },
        )
        sec = self._call(
            "create_section_drawing_view",
            {
                "parent_view_id": front["view_journal_id"],
                "view_position": [270.0, 140.0, 0.0],
                "orientation": "horizontal",
                "section_label": "C",
            },
        )
        self.assertEqual("C-C", sec["section_label"])

        det = self._call(
            "create_detail_drawing_view",
            {
                "parent_view_id": front["view_journal_id"],
                "view_position": [270.0, 290.0, 0.0],
                "radius_mm": 12.0,
                "detail_label": "D",
            },
        )
        self.assertAlmostEqual(1.0, det["scale"])

        exp_view = self._call(
            "place_exploded_drawing_view",
            {
                "explosion_name": "MANUAL_EXP",
                "view_position": [470.0, 300.0, 0.0],
                "scale": 0.25,
                "hide_in_other_views": True,
            },
        )
        self.assertIn("FRONT_V", exp_view["non_exploded_views_preserved"])

        # Stress-test auto-balloons with 14 dense BOM items to confirm ring expansion prevents overlap
        dense_bom = [
            {
                "item_number": idx,
                "part_no": "PART_%02d" % idx,
                "part_name": "Component %d" % idx,
                "quantity": (idx % 3) + 1,
                "representative_component_id": self.part._components[idx % len(self.part._components)].Name,
            }
            for idx in range(1, 15)
        ]
        dense_balloons = self._call(
            "create_drawing_auto_balloons",
            {
                "view_id": exp_view["view_journal_id"],
                "explosion_name": "MANUAL_EXP",
                "balloon_size": 8.0,
                "bom_items": dense_bom,
            },
        )
        self.assertEqual(14, dense_balloons["balloon_count"])
        self.assertTrue(dense_balloons["collision_free"])
        self.assertGreaterEqual(dense_balloons["min_center_distance_mm"], 8.0)

    def test_cam_and_drawing_validation_guards(self):
        # Conflicting stepover_mm and stepover_percent is rejected cleanly
        conflict_raw = self.remote_ops.handle(
            json.dumps(
                {
                    "id": "bad-stepover",
                    "method": "create_cam_standard_operation",
                    "params": {
                        "name": "OP_BAD",
                        "operation_type": "cavity_mill",
                        "tool_name": "T01_END_MILL",
                        "stepover_mm": 5.0,
                        "stepover_percent": 50.0,
                    },
                }
            )
        )
        self.assertFalse(json.loads(conflict_raw)["ok"])

        # NC inspection blocks path traversal outside NX_MCP_WORKSPACE
        traversal_raw = self.remote_ops.handle(
            json.dumps(
                {
                    "id": "bad-nc-path",
                    "method": "inspect_cam_nc_output",
                    "params": {"file_name": "../outside.nc"},
                }
            )
        )
        self.assertFalse(json.loads(traversal_raw)["ok"])


if __name__ == "__main__":
    unittest.main()
