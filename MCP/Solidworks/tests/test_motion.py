from __future__ import annotations

import unittest

from solidworks_mcp.motion import add_distance_motor, create_motion_study, list_motion_studies


class FakeMotionFeature:
    def __init__(self) -> None:
        self.Name = "Motor1"


class FakeMotorDefinition:
    def __init__(self) -> None:
        self.DirectionReference = None
        self.ReverseDirection = False
        self.distance_call: tuple[float, float, float] | None = None

    def DistanceMotor(self, displacement: float, start: float, duration: float) -> None:
        self.distance_call = (displacement, start, duration)


class FakeStudy:
    def __init__(self, name: str = "Study 1") -> None:
        self.Name = name
        self.StudyType = 1
        self.duration = 5.0
        self.active = False
        self.definition: FakeMotorDefinition | None = None

    def GetDuration(self) -> float:
        return self.duration

    def SetDuration(self, value: float) -> bool:
        self.duration = value
        return True

    def IsActive(self) -> bool:
        return self.active

    def Activate(self) -> None:
        self.active = True

    def GetMotionFeaturesCount(self) -> int:
        return 0

    def CreateDefinition(self, feature_id: int) -> FakeMotorDefinition:
        self.definition = FakeMotorDefinition()
        return self.definition

    def CreateFeature(self, definition: FakeMotorDefinition) -> FakeMotionFeature:
        return FakeMotionFeature()


class FakeManager:
    def __init__(self) -> None:
        self.studies: dict[str, FakeStudy] = {}

    def GetMotionStudyNames(self) -> list[str]:
        return list(self.studies)

    def GetMotionStudy(self, name: str) -> FakeStudy | None:
        return self.studies.get(name)

    def CreateMotionStudy(self) -> FakeStudy:
        study = FakeStudy()
        self.studies[study.Name] = study
        return study

    def ActivateMotionStudy(self, name: str) -> bool:
        study = next((item for item in self.studies.values() if item.Name == name), None)
        if study is None:
            return False
        study.active = True
        self.studies = {item.Name: item for item in self.studies.values()}
        return True


class FakeSelectionManager:
    def GetSelectedObject6(self, index: int, mark: int) -> object:
        return object()


class FakeExtension:
    def __init__(self, manager: FakeManager) -> None:
        self.manager = manager

    def GetMotionStudyManager(self) -> FakeManager:
        return self.manager

    def SelectByID2(self, *args: object) -> bool:
        return True


class FakeModel:
    def __init__(self) -> None:
        self.manager = FakeManager()
        self.Extension = FakeExtension(self.manager)
        self.SelectionManager = FakeSelectionManager()

    def ClearSelection2(self, clear: bool) -> None:
        return None


class MotionTests(unittest.TestCase):
    def test_create_and_list_motion_study(self) -> None:
        model = FakeModel()
        result = create_motion_study(model, "ZQ3_Deploy", "animation", 12.0)
        self.assertEqual(result["name"], "ZQ3_Deploy")
        self.assertEqual(result["duration_seconds"], 12.0)
        self.assertTrue(result["active"])
        self.assertEqual(list_motion_studies(model)["study_count"], 1)

    def test_add_timed_rotary_distance_motor(self) -> None:
        model = FakeModel()
        create_motion_study(model, "Deploy", "animation", 8.0)
        result = add_distance_motor(
            model,
            "Deploy",
            "rotary",
            {"name": "HingeAxis@Leg-1", "entity_type": "AXIS"},
            70.0,
            2.0,
            1.5,
            motor_name="LegDeploy",
        )
        study = model.manager.GetMotionStudy("Deploy")
        self.assertEqual(study.definition.distance_call, (70.0, 2.0, 1.5))
        self.assertEqual(result["motor_name"], "LegDeploy")
        self.assertEqual(result["displacement_unit"], "deg")


if __name__ == "__main__":
    unittest.main()
