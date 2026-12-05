from __future__ import annotations

import unittest

from solidworks_mcp.parameters import list_equations, set_document_units, set_global_variables


class FakeEquationManager:
    def __init__(self) -> None:
        self.equations = ['"Existing" = 1mm']

    def GetCount(self) -> int:
        return len(self.equations)

    def Equation(self, index: int) -> str:
        return self.equations[index]

    def Add3(self, index: int, equation: str, solve: bool, scope: int, names: object) -> int:
        self.equations.insert(index, equation)
        return index

    def SetEquationAndConfigurationOption(
        self, index: int, equation: str, scope: int, names: object
    ) -> int:
        self.equations[index] = equation
        return index


class FakeLegacyEquationManager:
    def __init__(self) -> None:
        self.equations: list[str] = []

    def GetCount(self) -> int:
        return len(self.equations)

    def Equation(self, index: int) -> str:
        return self.equations[index]

    def Add2(self, index: int, equation: str, solve: bool) -> int:
        self.equations.insert(index, equation)
        return index

    def SetEquationAndConfigurationOption(
        self, index: int, equation: str, scope: int, names: object
    ) -> int:
        self.equations[index] = equation
        return index


class FakeModel:
    def __init__(self) -> None:
        self.manager = FakeEquationManager()
        self.units_call: tuple[object, ...] | None = None
        self.rebuilds = 0

    def GetEquationMgr(self) -> FakeEquationManager:
        return self.manager

    def SetUnits(self, *args: object) -> None:
        self.units_call = args

    def EditRebuild3(self) -> bool:
        self.rebuilds += 1
        return True


class ParameterTests(unittest.TestCase):
    def test_sets_mmgs_units(self) -> None:
        model = FakeModel()
        result = set_document_units(model, "MMGS", 4)
        self.assertEqual(model.units_call, (0, 0, 0, 4, False))
        self.assertEqual(result["length_unit"], "mm")

    def test_upserts_global_variables_and_reads_them_back(self) -> None:
        model = FakeModel()
        result = set_global_variables(
            model,
            [
                {"name": "Existing", "value": 2.5, "unit": "mm"},
                {"name": "StageGap", "value": 800, "unit": "mm"},
            ],
        )
        self.assertEqual([item["action"] for item in result["writes"]], ["updated", "created"])
        self.assertEqual(model.manager.equations, ['"Existing" = 2.5mm', '"StageGap" = 800mm'])
        self.assertEqual(list_equations(model)["equation_count"], 2)
        self.assertEqual(model.rebuilds, 1)

    def test_falls_back_to_add2_for_all_configurations(self) -> None:
        model = FakeModel()
        model.manager = FakeLegacyEquationManager()
        result = set_global_variables(
            model,
            [{"name": "StageGap", "value": 800, "unit": "mm"}],
            configuration="all",
        )
        self.assertEqual(result["writes"][0]["equation"], '"StageGap" = 800mm')


if __name__ == "__main__":
    unittest.main()
