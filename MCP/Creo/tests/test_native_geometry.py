import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from jsonschema import validate

from creo_mcp import geometry_toolkit
from creo_mcp.creoson import CreosonClient, CreosonError
from creo_mcp.native import NativeError, TOOLS, _plan, execute


class GeometryPlanTests(unittest.TestCase):
    def plan(self, steps, target=None):
        request = {"target": target or {"model_key": "a" * 32, "revision": 6}, "steps": steps}
        validate(request, TOOLS["creo_build_submit"].inputSchema)
        return _plan(request)

    def test_surface_steps_follow_a_named_quilt_and_preserve_direction(self):
        plan = self.plan([
            {"kind": "profile", "id": "profile", "plane": "XY", "shapes": [
                {"kind": "circle", "center_mm": [0, 0], "diameter_mm": 12}]},
            {"kind": "fill_profile", "id": "cap", "profile": "profile"},
            {"kind": "offset_surface", "id": "offset", "surface": {"surface_step": "cap"},
             "offset_mm": 3, "direction": "reverse"},
            {"kind": "thicken_surface", "id": "finished", "surface": {"surface_step": "cap"},
             "wall_mm": 2, "separate_body": True},
        ], {"new_part": "surface_test"})
        self.assertEqual([step["op"] for step in plan["operations"]],
                         ["sketch", "surface_fill", "surface_offset", "thicken"])
        self.assertEqual(plan["operations"][2]["reference"], {"kind": "quilt_feature", "label": "cap"})
        self.assertEqual(plan["operations"][2]["side"], "negative")
        self.assertTrue(plan["operations"][-1]["new_body"])

    def test_changed_quilt_must_be_read_back_before_reuse(self):
        with self.assertRaisesRegex(NativeError, "verified surface ID"):
            self.plan([
                {"kind": "offset_surface", "id": "offset", "surface": {"quilt_id": 7}, "offset_mm": 3},
                {"kind": "thicken_surface", "id": "finished", "surface": {"surface_step": "offset"}, "wall_mm": 2},
            ])

    def test_rejects_self_cut_and_removal_without_a_saved_revision(self):
        cut = {"kind": "combine_bodies", "id": "cut", "target_body": 4, "other_bodies": [4], "operation": "cut"}
        with self.assertRaisesRegex(NativeError, "cannot also be a cutter"):
            self.plan([cut])
        remove = {"kind": "remove_features", "id": "remove", "feature_ids": [12]}
        with self.assertRaisesRegex(NativeError, "reviewed model revision"):
            self.plan([remove], {"new_part": "a_part"})
        operation = self.plan([remove])["operations"][0]
        self.assertEqual(operation, {"op": "feature_state", "action": "delete", "targets": [12],
                                     "include_dependencies": False})

    def test_library_path_and_binding_use_exact_file_and_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            library = Path(tmp) / "mount.gph.1"
            library.touch()
            place = {"kind": "place_library_feature", "id": "mount", "library": str(library),
                     "bindings": [{"prompt": "Support hole face", "item": {"type": "face", "id": 42}}]}
            wire = self.plan([place])["operations"][0]
            self.assertEqual(wire["file_path"], str(library.resolve()))
            self.assertEqual(wire["references"], {"Support hole face": {"kind": "surface", "id": 42}})
            place["bindings"].append({"prompt": "support hole face", "item": {"type": "face", "id": 43}})
            with self.assertRaisesRegex(NativeError, "appear once"):
                self.plan([place])


class GeometryToolkitTests(unittest.TestCase):
    def test_requires_receipt_from_actual_body_partition(self):
        current = CreosonClient("http://127.0.0.1:9056/creoson")
        source = {"model": "block.prt", "body_id": 2, "cutter": {"plane_id": 5}, "operation": "trim",
                  "keep_region": "second"}
        runner = Path("fixture.exe")
        with patch("creo_mcp.geometry_toolkit.request") as request:
            request.return_value = {"feature_id": 12, "body_count": 1, "active_bodies": 1,
                                    "previous_active_bodies": 1}
            result = geometry_toolkit.partition_body(current, source, runner=runner)
            self.assertTrue(result["verified"])
            self.assertEqual(request.call_args.args[2],
                             ["body_partition", "block", "trim", "2", "surface", "5", "1", "0"])
            request.return_value = {"body_count": 1}
            with self.assertRaisesRegex(CreosonError, "incomplete geometry evidence"):
                geometry_toolkit.partition_body(current, source, runner=runner)


class LibraryReadbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_completed_scan_exposes_only_prompts_and_variable_dimensions(self):
        key = "a" * 32
        read = AsyncMock(return_value={"status": "succeeded", "data": {"operations_result": [
            {"op": "udf_inspect", "metadata": {"references": [{"prompt": "Seat", "type": 5, "private": "hidden"}],
                                              "dimensions": [{"name": "d4", "default_value": 10}]}}
        ]}})
        result = await execute("creo_build_library_prompts", {"job_key": key}, SimpleNamespace(call=read))
        self.assertEqual(result["references"], [{"prompt": "Seat", "type": 5}])
        self.assertEqual(result["dimensions"], [{"name": "d4", "default_value": 10}])
        self.assertEqual(read.call_args.args[1]["section"], "operations_result")
