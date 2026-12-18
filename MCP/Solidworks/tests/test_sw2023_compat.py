import unittest

from solidworks_mcp.interactive import inspect_relations
from solidworks_mcp.native_features import _last_feature, feature_names, select_plane


class _FakeFeature:
    def __init__(self, name, ftype, next_feat=None, prop_style=False):
        self.Name = name
        self._ftype = ftype
        self._next = next_feat
        self.selected = False
        if prop_style:
            self.GetTypeName2 = ftype
            self.GetNextFeature = next_feat
        else:
            self.GetTypeName2 = lambda: self._ftype
            self.GetNextFeature = lambda: self._next

    def Select2(self, append, mark):
        self.selected = True
        return True

    def GetParents(self):
        return ()

    def GetChildren(self):
        return ()


class _FakeExtension:
    def __init__(self, accepted, reject_non_none_callout=False):
        self.accepted = set(accepted)
        self.reject_non_none_callout = reject_non_none_callout

    def SelectByID2(self, name, etype, x, y, z, append, mark, callout, opt):
        if self.reject_non_none_callout and callout is not None:
            raise TypeError("SW2023 VARIANT callout rejected")
        return etype == "PLANE" and name in self.accepted


class _FakeModel:
    def __init__(self, accepted_planes, features, reject_callout=False, prop_style=False):
        self.Extension = _FakeExtension(accepted_planes, reject_callout)
        self._features = features
        if prop_style:
            self.FirstFeature = features[0] if features else None
        else:
            self.FirstFeature = lambda: (features[0] if features else None)

    def ClearSelection2(self, all_flag):
        pass

    def GetBodies2(self, body_type, visible_only):
        return ()


class Sw2023CompatTests(unittest.TestCase):
    def test_select_plane_localized_and_refplane_fallback(self):
        m_zh = _FakeModel(["前视基准面", "上视基准面", "右视基准面"], [])
        self.assertEqual(select_plane(m_zh, "Front Plane"), "前视基准面")
        self.assertEqual(select_plane(m_zh, "XZ"), "上视基准面")

        m_en = _FakeModel(["Front Plane", "Top Plane", "Right Plane"], [], reject_callout=True)
        self.assertEqual(select_plane(m_en, "右视基准面"), "Right Plane")

        f3 = _FakeFeature("Custom_YZ", "RefPlane", None, prop_style=True)
        f2 = _FakeFeature("Custom_XZ", "RefPlane", f3, prop_style=True)
        f1 = _FakeFeature("Custom_XY", "RefPlane", f2, prop_style=True)
        f0 = _FakeFeature("Origin", "OriginProfileFeature", f1, prop_style=True)
        m_custom = _FakeModel([], [f0, f1, f2, f3], prop_style=True)

        self.assertEqual(select_plane(m_custom, "Top Plane"), "Custom_XZ")
        self.assertTrue(f2.selected)

        with self.assertRaises(RuntimeError) as ctx:
            select_plane(m_custom, "NonExistentPlane")
        self.assertIn("Custom_XY", str(ctx.exception))

    def test_feature_tree_traversal_skips_sw2023_none_slots_and_empty_docs(self):
        class SparseReverseModel:
            def GetFeatureCount(self):
                return 5

            def FeatureByPositionReverse(self, pos):
                return {
                    0: _FakeFeature("Fillet1", "Fillet"),
                    1: _FakeFeature("Boss-Extrude1", "Extrusion"),
                    2: _FakeFeature("Front Plane", "RefPlane"),
                    3: None,
                    4: None,
                }.get(pos)

            def GetBodies2(self, body_type, visible_only):
                return ()

        names = feature_names(SparseReverseModel())
        self.assertEqual(
            names,
            [
                {"name": "Front Plane", "type": "RefPlane"},
                {"name": "Boss-Extrude1", "type": "Extrusion"},
                {"name": "Fillet1", "type": "Fillet"},
            ],
        )
        self.assertEqual(_last_feature(SparseReverseModel()).Name, "Fillet1")

        relations = inspect_relations(SparseReverseModel(), include_topology=False)
        self.assertTrue(relations["ok"])
        self.assertEqual(relations["feature_count_returned"], 3)

        class EmptyModel:
            def FirstFeature(self):
                return None

            def GetFeatureCount(self):
                return 0

        self.assertEqual(feature_names(EmptyModel()), [])


if __name__ == "__main__":
    unittest.main()
