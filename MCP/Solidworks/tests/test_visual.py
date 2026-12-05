from __future__ import annotations

import unittest

from solidworks_mcp.visual import set_visual_properties


class FakeModel:
    def __init__(self) -> None:
        self.MaterialPropertyValues = [0.0] * 9
        self.rebuilds = 0

    def EditRebuild3(self) -> bool:
        self.rebuilds += 1
        return True


class VisualTests(unittest.TestCase):
    def test_sets_document_visual_properties_with_readback(self) -> None:
        model = FakeModel()
        result = set_visual_properties(model, [220, 40, 30], transparency=0.25)
        self.assertEqual(result["readback_rgb"], [220, 40, 30])
        self.assertAlmostEqual(result["transparency"], 0.25)
        self.assertEqual(model.rebuilds, 1)


if __name__ == "__main__":
    unittest.main()
