from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from solidworks_mcp.assembly import (
    _com_value,
    add_mate,
    check_interference,
    inspect_assembly,
    list_component_faces,
    list_mates,
)
from solidworks_mcp.contracts import ContractError


class FakeComponent:
    def __init__(self, name: str) -> None:
        self.Name2 = name
        self.ReferencedConfiguration = "Default"
        self.Visible = 1
        self.Solving = 0

    def GetPathName(self) -> str:
        return f"C:/parts/{self.Name2}.sldprt"

    def GetSuppression2(self) -> int:
        return 2

    def GetConstrainedStatus(self) -> int:
        return 3

    def IsFixed(self) -> bool:
        return self.Name2 == "Core-1"


class FakeMateFeature:
    def __init__(self) -> None:
        self.Name = "Mate1"


class FakeMate:
    def __init__(self) -> None:
        self.feature = FakeMateFeature()

    def GetFeature(self) -> FakeMateFeature:
        return self.feature


class FakeInterference:
    def __init__(self, components: list[FakeComponent], volume: float) -> None:
        self.Components = components
        self.Volume = volume

    def GetComponentCount(self) -> int:
        return len(self.Components)


class FakeInterferenceManager:
    def __init__(self, components: list[FakeComponent]) -> None:
        self.items = [FakeInterference(components, 1e-6)]
        self.done = False

    def GetInterferences(self) -> list[FakeInterference]:
        return self.items

    def GetInterferenceCount(self) -> int:
        return len(self.items)

    def Done(self) -> None:
        self.done = True


class FakeExtension:
    def __init__(self) -> None:
        self.selections: list[tuple[str, str, bool, int]] = []

    def SelectByID2(
        self, name: str, entity_type: str, x: float, y: float, z: float,
        append: bool, mark: int, data: object, option: int,
    ) -> bool:
        self.selections.append((name, entity_type, append, mark))
        return True


class FakeAssembly:
    def __init__(self) -> None:
        self.components = [FakeComponent("Core-1"), FakeComponent("Booster-1")]
        self.Extension = FakeExtension()
        self.InterferenceDetectionManager = FakeInterferenceManager(self.components)
        self.rebuilds = 0
        self.mate_args: tuple[object, ...] | None = None
        self.ConfigurationManager = SimpleNamespace(ActiveConfiguration=SimpleNamespace(Name="Default"))

    def GetTitle(self) -> str:
        return "Fixture.SLDASM"

    def GetPathName(self) -> str:
        return "C:/assemblies/Fixture.SLDASM"

    def GetType(self) -> int:
        return 2

    def GetComponents(self, top_level_only: bool) -> list[FakeComponent]:
        return self.components

    def ClearSelection2(self, clear: bool) -> None:
        return None

    def AddMate5(self, *args: object) -> FakeMate:
        self.mate_args = args
        return FakeMate()

    def EditRebuild3(self) -> bool:
        self.rebuilds += 1
        return True


class AssemblyTests(unittest.TestCase):
    def test_callable_com_property_is_not_invoked_as_a_method(self) -> None:
        class DispatchProperty:
            _oleobj_ = object()

            def __call__(self):
                raise AssertionError("The COM object's default member was invoked")

        child = DispatchProperty()
        self.assertIs(_com_value(SimpleNamespace(GetFirstSubFeature=child), "GetFirstSubFeature"), child)

    def test_inspection_reports_component_constraint_state(self) -> None:
        result = inspect_assembly(FakeAssembly())
        self.assertEqual(result["component_count"], 2)
        self.assertEqual(result["constraint_summary"], {"fully_constrained": 2})
        self.assertEqual(result["components"][1]["solving"], "rigid")

    def test_limit_distance_mate_converts_limits_to_metres(self) -> None:
        model = FakeAssembly()
        result = add_mate(
            model,
            "limit_distance",
            [
                {"name": "Face<1>@Core-1", "entity_type": "FACE"},
                {"name": "Face<1>@Booster-1", "entity_type": "FACE"},
            ],
            mate_name="StageTravel",
            distance_mm=0,
            lower_limit_mm=0,
            upper_limit_mm=800,
        )
        self.assertEqual(result["mate_name"], "StageTravel")
        # swMateDISTANCE uses the upper/lower bounds for limit distance; 13 is rack and pinion.
        self.assertEqual(model.mate_args[0], 5)
        self.assertEqual(result["distance_limits_mm"], [0.0, 800.0])
        self.assertEqual(model.mate_args[4], 0.8)
        self.assertEqual(model.rebuilds, 1)

    def test_lists_mates_under_folders_and_preserves_unknown_diagnostics(self) -> None:
        model = FakeAssembly()
        entity = SimpleNamespace(ReferenceComponent=model.components[0], ReferenceType=4, ReferenceType2=2)
        mate = SimpleNamespace(Type=1, Alignment=0, GetMateEntityCount=lambda: 2,
                               MateEntity=lambda index: entity if index == 0 else None)
        feature = SimpleNamespace(
            Name="Coaxial", GetTypeName2=lambda: "MateConcentric", GetSpecificFeature2=lambda: mate,
            IsSuppressed2=lambda *_: [False], GetErrorCode2=lambda: (3, True),
            GetNextSubFeature=lambda: None,
        )
        suppressed = SimpleNamespace(
            Name="Travel", GetTypeName2=lambda: "MateDistance", GetSpecificFeature2=lambda: None,
            IsSuppressed2=lambda *_: [True], GetNextSubFeature=lambda: None,
        )
        folder = SimpleNamespace(GetTypeName2=lambda: "FtrFolder", GetFirstSubFeature=lambda: feature,
                                 GetNextSubFeature=lambda: suppressed)
        group = SimpleNamespace(GetTypeName2=lambda: "MateGroup", GetFirstSubFeature=lambda: folder)
        model.GetFeatureCount = lambda: 1
        model.FeatureByPositionReverse = lambda _: group

        self.assertTrue(list_mates(model, limit=1)["truncated"])
        rows = list_mates(model)["mates"]
        self.assertEqual([row["name"] for row in rows], ["Coaxial", "Travel"])
        self.assertEqual(rows[0]["entities"][0]["component_name"], "Core-1")
        self.assertEqual(rows[0]["entities"][0]["selection_type_code"], 2)
        self.assertEqual(rows[0]["entities"][1]["status"], "unavailable")
        self.assertTrue(rows[0]["feature_warning"])
        self.assertTrue(rows[1]["suppressed"])
        self.assertIsNone(rows[1]["feature_error_code"])

    def test_gets_component_face_reference_and_uses_it_with_named_mate_reference(self) -> None:
        model = FakeAssembly()
        component = model.components[0]
        cylinder = SimpleNamespace(IsCylinder=True, CylinderParams=[0, 0, 0, 0, 0, 1, 0.012])
        face = SimpleNamespace(GetSurface=lambda: cylinder, GetArea=lambda: 0.00025, GetNextFace=lambda: None,
                               GetComponent=lambda: component)
        selections = []
        face.Select4 = lambda append, data: selections.append((append, data.Mark)) or True
        body = SimpleNamespace(GetFirstFace=lambda: face)
        component.GetBodies3 = lambda kind, *_: ((body,) if kind == 0 else (), None)
        model.Extension.GetPersistReference3 = lambda _: b"native-ref"
        model.SelectionManager = SimpleNamespace(CreateSelectData=SimpleNamespace)
        result = list_component_faces(model, "Core-1", "cylinder")
        record = result["faces"][0]
        reference = record["mate_reference"]
        self.assertEqual(record["radius_mm"], 12.0)
        self.assertEqual(record["area_mm2"], 250.0)
        self.assertEqual(reference["assembly_context"]["configuration"], "Default")
        named_ref = {"name": "Front Plane", "entity_type": "PLANE"}
        with patch("solidworks_mcp.assembly._resolve_token", return_value=(face, 0)) as resolve:
            add_mate(model, "coincident", [named_ref, {**reference, "mark": 2}])
            self.assertEqual(selections, [(True, 2)])
            self.assertEqual(model.Extension.selections, [("Front Plane", "PLANE", False, 1)])
            model.ConfigurationManager.ActiveConfiguration.Name = "Alternate"
            with self.assertRaisesRegex(ContractError, "different assembly or configuration"):
                add_mate(model, "coincident", [named_ref, reference])
            self.assertEqual(resolve.call_count, 1)

    def test_interference_reports_volume_and_closes_manager(self) -> None:
        model = FakeAssembly()
        result = check_interference(model)
        self.assertEqual(result["interference_count"], 1)
        self.assertAlmostEqual(result["interferences"][0]["volume_mm3"], 1000.0)
        self.assertTrue(model.InterferenceDetectionManager.done)

    def test_interference_count_read_failure_is_not_reported_as_zero(self) -> None:
        model = FakeAssembly()
        manager = model.InterferenceDetectionManager

        def unavailable() -> int:
            raise RuntimeError("count unavailable")

        with patch.object(manager, "GetInterferenceCount", new=unavailable):
            result = check_interference(model)
        self.assertEqual(result["result_status"], "incomplete")
        self.assertIsNone(result["interference_count"])
        self.assertEqual(result["issues"][0]["stage"], "read_count")
        self.assertEqual(len(result["interferences"]), 1)
        self.assertTrue(manager.done)

    def test_count_mismatch_preserves_valid_rows_and_flags_invalid_volume(self) -> None:
        model = FakeAssembly()
        manager = model.InterferenceDetectionManager
        manager.items.append(FakeInterference(model.components, float("nan")))
        with patch.object(manager, "GetInterferenceCount", new=lambda: 3):
            result = check_interference(model)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reported_interference_count"], 3)
        self.assertIsNone(result["interference_count"])
        self.assertEqual(len(result["interferences"]), 1)
        self.assertEqual([issue["stage"] for issue in result["issues"]], ["read_count", "read_detail"])

    def test_interference_zero_requires_successful_completion(self) -> None:
        model = FakeAssembly()
        manager = model.InterferenceDetectionManager
        manager.items.clear()
        result = check_interference(model)
        self.assertEqual(result["result_status"], "complete")
        self.assertEqual(result["interference_count"], 0)

        def cleanup_failed() -> None:
            raise RuntimeError("cleanup failed")

        with patch.object(manager, "Done", new=cleanup_failed):
            result = check_interference(model)
        self.assertIsNone(result["interference_count"])
        self.assertEqual(result["issues"][0]["stage"], "cleanup")


if __name__ == "__main__":
    unittest.main()
