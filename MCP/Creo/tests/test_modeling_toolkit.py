"""Unit tests for native Creo feature-tree modeling tools and Draft 2020-12 JSON Schemas."""

import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from jsonschema import Draft202012Validator, ValidationError, validate

from creo_mcp import modeling_toolkit
from creo_mcp.creoson import CreosonClient, CreosonError
from creo_mcp.server import create_server


def _assert_no_draft07_tuple_items(node, path: str = "$") -> None:
    """Recursively ensure no JSON Schema node uses Draft-07 array-typed `items: [...]`."""
    if isinstance(node, dict):
        if "items" in node:
            assert not isinstance(node["items"], list), (
                f"Draft-07 array-typed 'items' found at {path}.items (forbidden by DeepSeek/OpenAI Draft 2020-12)"
            )
        for key, value in node.items():
            _assert_no_draft07_tuple_items(value, f"{path}.{key}")
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            _assert_no_draft07_tuple_items(item, f"{path}[{idx}]")


def _make_fake_runner(tmp_dir: str, protocol: int) -> Path:
    runner = Path(tmp_dir) / "creo_skeleton.exe"
    runner.write_bytes(b"")
    comm = Path(tmp_dir) / "pro_comm_msg.exe"
    comm.write_bytes(b"")
    runner.with_suffix(".json").write_text(
        json.dumps({"protocol": protocol, "pro_comm_msg_exe": str(comm)}),
        encoding="utf-8",
    )
    return runner


class ModelingSchemaAndGatingTests(unittest.TestCase):
    def test_protocol_version_gating(self):
        with tempfile.TemporaryDirectory() as tmp:
            v2_runner = _make_fake_runner(tmp, 2)
            self.assertEqual(modeling_toolkit.tools(v2_runner), {})

            v3_runner = _make_fake_runner(tmp, 3)
            enabled = modeling_toolkit.tools(v3_runner)
            for expected in (
                "creo_inspect_references",
                "creo_datum_plane_offset",
                "creo_extrude_feature",
                "creo_pattern_feature",
                "creo_edge_round",
                "creo_edge_chamfer",
                "creo_revolve_feature",
                "creo_hole_feature",
                "creo_assembly_cutout",
                "creo_native_part_create",
                "creo_native_part_save",
            ):
                self.assertIn(expected, enabled)
            self.assertNotIn("creo_helical_sweep_feature", enabled)

            v4_runner = _make_fake_runner(tmp, 4)
            enabled_v4 = modeling_toolkit.tools(v4_runner)
            self.assertEqual(len(enabled_v4), 12)
            self.assertIn("creo_helical_sweep_feature", enabled_v4)

    def test_all_modeling_schemas_are_strict_draft_2020_12_without_tuple_items(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = _make_fake_runner(tmp, 4)
            tool_map = modeling_toolkit.tools(runner)
            self.assertEqual(len(tool_map), 12)
            for name, entry in tool_map.items():
                schema_obj = entry.tool.inputSchema
                Draft202012Validator.check_schema(schema_obj)
                _assert_no_draft07_tuple_items(schema_obj, path=name)

            # Verify 2D point schemas specifically match DeepSeek/OpenAI Draft 2020-12 format
            self.assertEqual(
                modeling_toolkit.POINT2,
                {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
            )
            self.assertEqual(modeling_toolkit.POINTS2["items"], modeling_toolkit.POINT2)

            # Verify extrude polygon schema validates hexagon points cleanly
            extrude_schema = tool_map["creo_extrude_feature"].tool.inputSchema
            hex_pts = [
                [5.0 * math.cos(math.radians(60 * i)), 5.0 * math.sin(math.radians(60 * i))]
                for i in range(6)
            ]
            validate(
                {
                    "model": "plate.prt",
                    "mode": "cut",
                    "sketch_plane": {"surface_id": 42},
                    "section": {"kind": "polygon", "points_mm": hex_pts},
                    "depth_type": "through_all",
                },
                extrude_schema,
            )
            with self.assertRaises(ValidationError):
                validate(
                    {
                        "model": "plate.prt",
                        "mode": "cut",
                        "sketch_plane": {"surface_id": 42},
                        "section": {"kind": "polygon", "points_mm": [[0, 0, 0], [1, 0], [0, 1]]},
                        "depth_type": "through_all",
                    },
                    extrude_schema,
                )

    def test_server_registers_modeling_tools_when_protocol_3(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = _make_fake_runner(tmp, 3)
            client = CreosonClient("http://127.0.0.1:9056/creoson")
            server = create_server(client, skeleton_runner=runner)
            self.assertIsNotNone(server)


class ModelingToolkitExecutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.runner = _make_fake_runner(self.tmp.name, 3)
        self.client = CreosonClient("http://127.0.0.1:9056/creoson")
        self.tools = modeling_toolkit.tools(self.runner)

    @patch("creo_mcp.skeleton_tools.subprocess.run")
    def test_extrude_sends_utf8_json_over_stdin_and_verifies_volume_receipt(self, run):
        run.return_value.stdout = json.dumps({
            "ok": True,
            "model": "plate.prt",
            "feature_id": 41,
            "feature_name": "BASE_PLATE",
            "feature_status": "ACTIVE",
            "volume_before_mm3": 0.0,
            "volume_after_mm3": 40000.0,
            "delta_volume_mm3": 40000.0,
            "mode": "protrusion",
            "depth_type": "blind",
            "depth_mm": 5.0,
        }).encode("utf-8")

        args = {
            "model": "plate.prt",
            "mode": "protrusion",
            "sketch_plane": {"datum_name": "FRONT"},
            "section": {"kind": "rectangle", "corner_a_mm": [-50, -40], "corner_b_mm": [50, 40]},
            "depth_type": "blind",
            "depth_mm": 5.0,
            "name": "BASE_PLATE",
        }
        result = self.tools["creo_extrude_feature"].execute(self.client, args)

        self.assertEqual(run.call_args.args[0], [str(self.runner), "json"])
        sent = json.loads(run.call_args.kwargs["input"].decode("utf-8"))
        self.assertEqual(sent["op"], "extrude_feature")
        self.assertEqual(sent["model"], "plate.prt")
        self.assertEqual(sent["section"]["kind"], "rectangle")
        self.assertTrue(result["verified"])
        self.assertEqual(result["feature_id"], 41)
        self.assertEqual(result["feature_status"], "ACTIVE")
        self.assertEqual(result["volume_before_mm3"], 0.0)
        self.assertEqual(result["volume_after_mm3"], 40000.0)
        self.assertEqual(result["delta_volume_mm3"], 40000.0)

    @patch("creo_mcp.skeleton_tools.subprocess.run")
    def test_regeneration_or_feature_failure_is_not_swallowed(self, run):
        run.return_value.stdout = json.dumps({
            "ok": False,
            "stage": "feature_failed",
            "toolkit_code": -1,
            "created": True,
            "message": "Feature is not ACTIVE or has regeneration failure flags.",
            "feature_id": 55,
            "feature_status": "UNREGENERATED",
            "status_flags": 192,
        }).encode("utf-8")

        with self.assertRaises(CreosonError) as ctx:
            self.tools["creo_edge_round"].execute(
                self.client, {"model": "plate.prt", "edge_ids": [10, 11], "radius_mm": 2.0}
            )
        self.assertEqual(ctx.exception.details["stage"], "feature_failed")
        self.assertEqual(ctx.exception.details["feature_id"], 55)
        self.assertEqual(ctx.exception.details["feature_status"], "UNREGENERATED")
        self.assertEqual(ctx.exception.details["status_flags"], 192)
        self.assertTrue(ctx.exception.details["write_accepted"])

    @patch("creo_mcp.skeleton_tools.subprocess.run")
    def test_rejects_non_active_readback_even_when_ok_true(self, run):
        run.return_value.stdout = json.dumps({
            "ok": True,
            "model": "plate.prt",
            "feature_id": 55,
            "feature_status": "SUPPRESSED",
            "volume_before_mm3": 40000.0,
            "volume_after_mm3": 40000.0,
            "delta_volume_mm3": 0.0,
        }).encode("utf-8")
        with self.assertRaisesRegex(CreosonError, "non-ACTIVE"):
            self.tools["creo_edge_chamfer"].execute(
                self.client, {"model": "plate.prt", "edge_ids": [10], "distance_mm": 1.0}
            )

    @patch("creo_mcp.skeleton_tools.subprocess.run")
    def test_pattern_verifies_member_ids_and_volume_delta(self, run):
        run.return_value.stdout = json.dumps({
            "ok": True,
            "model": "plate.prt",
            "feature_id": 88,
            "feature_status": "ACTIVE",
            "volume_before_mm3": 39675.24,
            "volume_after_mm3": 33504.81,
            "delta_volume_mm3": -6170.43,
            "pattern_type": "direction",
            "leader_feature_id": 51,
            "member_count": 20,
            "member_feature_ids": list(range(51, 71)),
        }).encode("utf-8")
        args = {
            "model": "plate.prt",
            "feature_id": 51,
            "pattern_type": "direction",
            "direction1": {"reference": {"datum_name": "RIGHT"}, "spacing_mm": 18.0, "count": 5},
            "direction2": {"reference": {"datum_name": "TOP"}, "spacing_mm": 18.0, "count": 4},
        }
        result = self.tools["creo_pattern_feature"].execute(self.client, args)
        self.assertTrue(result["verified"])
        self.assertEqual(result["member_count"], 20)
        self.assertEqual(len(result["member_feature_ids"]), 20)
        self.assertEqual(result["feature_id"], 88)

    def test_client_side_prevalidation_rejects_invalid_sections_and_patterns(self):
        # Open polyline rejected
        with self.assertRaisesRegex(CreosonError, "closed polyline"):
            self.tools["creo_extrude_feature"].execute(
                self.client,
                {
                    "model": "plate.prt",
                    "mode": "protrusion",
                    "sketch_plane": {"datum_name": "FRONT"},
                    "section": {"kind": "polyline", "points_mm": [[0, 0], [10, 0], [10, 10]], "closed": False},
                    "depth_type": "blind",
                    "depth_mm": 5.0,
                },
            )
        # through_all disallowed for protrusion
        with self.assertRaisesRegex(CreosonError, "cut mode"):
            self.tools["creo_extrude_feature"].execute(
                self.client,
                {
                    "model": "plate.prt",
                    "mode": "protrusion",
                    "sketch_plane": {"datum_name": "FRONT"},
                    "section": {"kind": "circle", "center_mm": [0, 0], "radius_mm": 5.0},
                    "depth_type": "through_all",
                },
            )
        # Circle with both radius_mm and diameter_mm rejected
        with self.assertRaisesRegex(CreosonError, "exactly one"):
            self.tools["creo_extrude_feature"].execute(
                self.client,
                {
                    "model": "plate.prt",
                    "mode": "protrusion",
                    "sketch_plane": {"datum_name": "FRONT"},
                    "section": {"kind": "circle", "radius_mm": 5.0, "diameter_mm": 10.0},
                    "depth_type": "blind",
                    "depth_mm": 5.0,
                },
            )
        # Non-finite coordinate rejected
        with self.assertRaisesRegex(CreosonError, "finite"):
            self.tools["creo_datum_plane_offset"].execute(
                self.client,
                {"model": "plate.prt", "reference": {"datum_name": "TOP"}, "offset_mm": float("nan")},
            )
        # Mixed direction + axis pattern rejected
        with self.assertRaisesRegex(CreosonError, "Do not mix"):
            self.tools["creo_pattern_feature"].execute(
                self.client,
                {
                    "model": "plate.prt",
                    "feature_id": 10,
                    "pattern_type": "direction",
                    "direction1": {"reference": {"datum_name": "RIGHT"}, "spacing_mm": 10.0, "count": 3},
                    "axis": {"axis_id": 5},
                },
            )
        # Revolve requires exactly one of axis_2d or axis_ref
        with self.assertRaisesRegex(CreosonError, "exactly one"):
            self.tools["creo_revolve_feature"].execute(
                self.client,
                {
                    "model": "shaft.prt",
                    "mode": "protrusion",
                    "sketch_plane": {"datum_name": "FRONT"},
                    "section": {"kind": "rectangle", "corner_a_mm": [10, 0], "corner_b_mm": [20, 10]},
                },
            )
        # Hole linear missing refs rejected; counterbore smaller than hole rejected
        with self.assertRaisesRegex(CreosonError, "Linear hole placement"):
            self.tools["creo_hole_feature"].execute(
                self.client,
                {
                    "model": "plate.prt",
                    "placement_type": "linear",
                    "placement_surface": {"surface_id": 18},
                    "diameter_mm": 6.0,
                },
            )
        with self.assertRaisesRegex(CreosonError, "counterbore.diameter_mm"):
            self.tools["creo_hole_feature"].execute(
                self.client,
                {
                    "model": "plate.prt",
                    "placement_type": "coaxial",
                    "placement_surface": {"surface_id": 18},
                    "axis": {"axis_id": 3},
                    "diameter_mm": 10.0,
                    "depth_type": "through_all",
                    "counterbore": {"diameter_mm": 8.0, "depth_mm": 2.0},
                },
            )
        # Assembly cutout blind requires depth_mm
        with self.assertRaisesRegex(CreosonError, "depth_mm is required"):
            self.tools["creo_assembly_cutout"].execute(
                self.client,
                {
                    "model": "assy.asm",
                    "sketch_plane": {"datum_name": "ASM_FRONT"},
                    "section": {"kind": "rectangle", "corner_a_mm": [-5, -5], "corner_b_mm": [5, 5]},
                    "depth_type": "blind",
                },
            )

    @patch("creo_mcp.skeleton_tools.subprocess.run")
    def test_p1_revolve_hole_and_assembly_cutout_execution(self, run):
        # 1. Revolve
        run.return_value.stdout = json.dumps({
            "ok": True,
            "model": "bushing.prt",
            "feature_id": 10,
            "feature_status": "ACTIVE",
            "volume_before_mm3": 0.0,
            "volume_after_mm3": 18849.556,
            "delta_volume_mm3": 18849.556,
            "mode": "protrusion",
            "angle_type": "blind",
            "angle_deg": 360.0,
            "axis_mode": "internal_2d",
        }).encode("utf-8")
        rev = self.tools["creo_revolve_feature"].execute(self.client, {
            "model": "bushing.prt",
            "mode": "protrusion",
            "sketch_plane": {"datum_name": "FRONT"},
            "section": {"kind": "rectangle", "corner_a_mm": [10, 0], "corner_b_mm": [20, 20]},
            "axis_2d": {"start_mm": [0, -5], "end_mm": [0, 25]},
        })
        self.assertTrue(rev["verified"])
        self.assertEqual(rev["axis_mode"], "internal_2d")

        # 2. Hole
        run.return_value.stdout = json.dumps({
            "ok": True,
            "model": "plate.prt",
            "feature_id": 62,
            "feature_status": "ACTIVE",
            "volume_before_mm3": 28800.0,
            "volume_after_mm3": 28121.416,
            "delta_volume_mm3": -678.584,
            "placement_type": "linear",
            "diameter_mm": 6.0,
            "depth_type": "through_all",
            "cbore_diameter_mm": 12.0,
            "cbore_depth_mm": 4.0,
        }).encode("utf-8")
        hle = self.tools["creo_hole_feature"].execute(self.client, {
            "model": "plate.prt",
            "placement_type": "linear",
            "placement_surface": {"surface_id": 18},
            "dim_ref1": {"datum_name": "RIGHT"},
            "dist1_mm": 12.0,
            "dim_ref2": {"datum_name": "TOP"},
            "dist2_mm": 8.0,
            "diameter_mm": 6.0,
            "depth_type": "through_all",
            "counterbore": {"diameter_mm": 12.0, "depth_mm": 4.0},
        })
        self.assertTrue(hle["verified"])
        self.assertEqual(hle["cbore_diameter_mm"], 12.0)

        # 3. Assembly cutout
        run.return_value.stdout = json.dumps({
            "ok": True,
            "model": "assy.asm",
            "feature_id": 15,
            "feature_status": "ACTIVE",
            "volume_before_mm3": 25000.0,
            "volume_after_mm3": 24000.0,
            "delta_volume_mm3": -1000.0,
            "depth_type": "through_all",
            "visible_in_parts": False,
            "intersection_mode": "explicit",
            "explicit_component_count": 2,
        }).encode("utf-8")
        acut = self.tools["creo_assembly_cutout"].execute(self.client, {
            "model": "assy.asm",
            "sketch_plane": {"datum_name": "ASM_FRONT"},
            "section": {"kind": "rectangle", "corner_a_mm": [-5, -5], "corner_b_mm": [5, 5]},
            "depth_type": "through_all",
            "component_ids": [9, 10],
        })
        self.assertTrue(acut["verified"])
        self.assertEqual(acut["delta_volume_mm3"], -1000.0)
        self.assertEqual(acut["explicit_component_count"], 2)

    @patch("creo_mcp.skeleton_tools.subprocess.run")
    def test_helical_sweep_protocol_v4_execution_and_validation(self, run):
        v4_runner = _make_fake_runner(self.tmp.name, 4)
        v4_tools = modeling_toolkit.tools(v4_runner)
        tool = v4_tools["creo_helical_sweep_feature"]

        # Reject conflicting axis specs and cut + new_body
        with self.assertRaises(CreosonError):
            tool.execute(self.client, {
                "model": "screw.prt",
                "mode": "cut",
                "radius_mm": 3.0,
                "pitch_mm": 1.1,
                "length_mm": 8.0,
                "axis_ref": {"axis_name": "A_1"},
                "axis_direction": [0.0, 0.0, 1.0],
                "section": {"kind": "polygon", "points_mm": [[-0.1, -0.3], [0.4, 0.0], [-0.1, 0.3]]},
            })
        with self.assertRaises(CreosonError):
            tool.execute(self.client, {
                "model": "screw.prt",
                "mode": "cut",
                "new_body": True,
                "radius_mm": 3.0,
                "pitch_mm": 1.1,
                "length_mm": 8.0,
                "section": {"kind": "polygon", "points_mm": [[-0.1, -0.3], [0.4, 0.0], [-0.1, 0.3]]},
            })

        run.return_value.stdout = json.dumps({
            "ok": True,
            "model": "screw.prt",
            "feature_id": 32,
            "feature_name": "M6_THREAD",
            "feature_status": "ACTIVE",
            "volume_before_mm3": 339.292,
            "volume_after_mm3": 327.190,
            "delta_volume_mm3": -12.102,
            "mode": "cut",
            "trajectory_feature_id": 30,
            "trajectory_curve_id": 31,
            "radius_mm": 3.0,
            "end_radius_mm": 3.0,
            "pitch_mm": 1.1,
            "length_mm": 8.0,
            "turns": 8.0 / 1.1,
            "right_handed": True,
            "axis_origin_mm": [0.0, 0.0, 0.0],
            "axis_direction": [0.0, 0.0, 1.0],
            "section_orientation": "constant_axial",
            "parametric": True,
            "parameters": {
                "pitch_param": "THREAD_PITCH",
                "length_param": "THREAD_LEN",
                "radius_param": "THREAD_R0",
                "z_start_param": "THREAD_Z0",
            },
            "section_frame": {
                "origin_mm": [3.0, 0.0, 1.5],
                "x_axis": [-1.0, 0.0, 0.0],
                "y_axis": [0.0, 0.0, 1.0],
                "normal": [0.0, 1.0, 0.0],
            },
        }).encode("utf-8")

        res = tool.execute(self.client, {
            "model": "screw.prt",
            "mode": "cut",
            "axis_ref": {"axis_name": "A_1"},
            "radius_mm": 3.0,
            "pitch_mm": 1.1,
            "length_mm": 8.0,
            "z_start_mm": 1.5,
            "pitch_param": "THREAD_PITCH",
            "section": {"kind": "polygon", "points_mm": [[-0.1, -0.3], [0.4, 0.0], [-0.1, 0.3]]},
            "name": "M6_THREAD",
        })
        sent = json.loads(run.call_args.kwargs["input"].decode("utf-8"))
        self.assertEqual(sent["op"], "helical_sweep_feature")
        self.assertEqual(sent["pitch_mm"], 1.1)
        self.assertTrue(res["verified"])
        self.assertEqual(res["feature_id"], 32)
        self.assertEqual(res["trajectory_feature_id"], 30)
        self.assertEqual(res["parameters"]["pitch_param"], "THREAD_PITCH")
        self.assertAlmostEqual(res["delta_volume_mm3"], -12.102, places=3)


if __name__ == "__main__":
    unittest.main()
