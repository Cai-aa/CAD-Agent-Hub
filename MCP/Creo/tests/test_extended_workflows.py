"""Regression tests for the expanded public workflows and their write boundaries."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from threading import RLock
from zipfile import ZipFile

import httpx
from jsonschema import ValidationError, validate

from creo_mcp import design_variants, native, native_extensions, session_modeling, windchill
from creo_mcp.creoson import CreosonError


ASSEMBLY_KEY = "a" * 32
PART_KEY = "b" * 32
JOB_KEY = "c" * 32


class NativeContracts(unittest.IsolatedAsyncioTestCase):
    async def test_batch_placement_is_one_revision_checked_native_job(self):
        recorded = []

        class Adapter:
            async def call(self, operation, payload, *, writes=False):
                recorded.append((operation, payload, writes))
                return {"job_id": JOB_KEY, "status": "queued", "model_id": ASSEMBLY_KEY}

        args = {"model_key": ASSEMBLY_KEY, "revision": 2, "components": [
            {"label": "base", "source_key": PART_KEY},
            {"label": "second", "source_key": PART_KEY, "position_mm": [50, 0, 0], "constraints": [
                {"relation": "align", "sibling": "base", "assembly_reference": {"type": "face", "id": 10},
                 "part_reference": {"type": "face", "id": 20}},
            ]},
        ]}
        tool = "creo_assembly_insert_batch"
        validate(args, native_extensions.TOOLS[tool].inputSchema)
        result = await native_extensions.execute(tool, args, Adapter())
        self.assertEqual(result["job_key"], JOB_KEY)
        [(operation, plan, writes)] = recorded
        self.assertEqual(operation, "creo_execute_plan")
        self.assertTrue(writes)
        self.assertEqual(plan["expected_revision"], 2)
        self.assertEqual(plan["operations"][1]["translation"], [50, 0, 0])
        self.assertEqual(plan["operations"][1]["constraints"][0]["assembly_component"], "base")

        args["components"].reverse()
        with self.assertRaisesRegex(native.NativeError, "has not been placed"):
            await native_extensions.execute(tool, args, Adapter())
        self.assertEqual(len(recorded), 1)

    async def test_native_profiles_and_table_validation(self):
        steps = [
            {"kind": "profile", "id": "layout", "plane": "XY", "shapes": [
                {"kind": "ellipse", "label": "outline", "center_mm": [0, 0], "radius_x_mm": 10, "radius_y_mm": 4},
                {"kind": "centerline", "label": "axis", "from_mm": [0, 0], "to_mm": [20, 0]},
            ], "constraints": [{"kind": "horizontal", "references": [{"entity": "axis"}]}]},
            {"kind": "drilled_hole", "id": "threaded_mount", "face_id": 1, "reference_a_id": 2, "reference_b_id": 3,
             "offsets_mm": [8, 9], "depth_mm": 12, "thread": {"series": "ISO", "size": "M6x1", "depth_mm": 6}},
        ]
        arguments = {"target": {"model_key": PART_KEY, "revision": 2}, "steps": steps}
        validate(arguments, native.TOOLS["creo_build_submit"].inputSchema)
        sketch, hole = native._plan(arguments)["operations"]
        self.assertEqual(sketch["entities"][0]["x_radius"], 10)
        self.assertEqual(sketch["constraints"], [{"type": "horizontal", "refs": [{"entity": "axis"}]}])
        self.assertEqual(hole["standard"], {"series": "ISO", "size": "M6x1", "thread_depth": 6})
        self.assertNotIn("diameter", hole)
        steps[1]["diameter_mm"] = 6
        with self.assertRaisesRegex(native.NativeError, "selects the drill diameter"):
            native._plan(arguments)

        with self.assertRaisesRegex(native.NativeError, "each column"):
            await native_extensions.execute("creo_drawing_build_table", {
                "model_key": PART_KEY, "revision": 2, "label": "table", "sheet": 1,
                "position_mm": [10, 10], "columns_mm": [20, 40], "cells": [["one cell"]],
            }, None)

    async def test_resident_writes_that_recycle_versions_require_explicit_tool_input(self):
        args = {"assembly": "layout", "sheet_part": "base", "feature": "wall", "feature_id": 56,
                "thickness_dimension": "d3", "wall_dimensions": {"length": "d1", "width": "d2"},
                "expected_size": {"length_mm": 100, "width_mm": 50}, "thickness_mm": 2}
        tool = "creo_sheet_flip_base_wall"
        with self.assertRaises(ValidationError):
            validate(args, session_modeling.TOOLS[tool].inputSchema)
        args["recycle_previous_versions"] = True
        validate(args, session_modeling.TOOLS[tool].inputSchema)
        _, payload = session_modeling._request(tool, args)
        self.assertEqual(payload["thickness_symbol"], "d3")
        self.assertEqual(payload["length_symbol"], "d1")


class ExportTests(unittest.TestCase):
    def test_bundle_delivery_checks_hashes_and_preserves_existing_destination(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            stage = root / "output"
            stage.mkdir()
            model = stage / "layout.asm"
            model.write_bytes(b"Creo native assembly")
            manifest = stage / "manifest.json"
            digest = hashlib.sha256(model.read_bytes()).hexdigest()
            entry = {"path": model.name, "status": "copied", "sha256": digest}
            manifest.write_text(json.dumps({"complete": True, "root": model.name, "files": [entry]}))
            data = {"status": "succeeded", "job_id": JOB_KEY, "output_directory": str(stage), "result": {
                "operations": [{"op": "export", "format": "native_bundle", "succeeded": True}],
                "native_bundle": {"manifest": str(manifest), "complete": True},
            }}
            target = root / "portable.zip"
            result = native_extensions._copy_export(data, str(target))
            self.assertTrue(result["file_verified"])
            with ZipFile(target) as zipped:
                self.assertEqual(zipped.read(model.name), model.read_bytes())
            with self.assertRaises(native.NativeError):
                native_extensions._copy_export(data, str(target))
            model.write_bytes(b"changed")
            bad = root / "changed.zip"
            with self.assertRaisesRegex(native.NativeError, "changed during delivery"):
                native_extensions._copy_export(data, str(bad))
            self.assertFalse(bad.exists())


class VariantTests(unittest.TestCase):
    class Creo:
        creo_version = 13

        def __init__(self, fail=None):
            self.transaction = RLock()
            self.values = {"left.prt": 5.0, "right.prt": 6.0}
            self.writes = []
            self.fail = fail

        def call(self, command, function, args=None, **flags):
            if (command, function) == ("dimension", "list"):
                return {"dimlist": [{"name": args["name"], "value": self.values[args["file"]]}]}
            if (command, function) == ("dimension", "set"):
                if args["file"] == self.fail:
                    raise CreosonError("Dimension is constrained.")
                self.writes.append((args["file"], args["value"]))
                self.values[args["file"]] = args["value"]
                return {"write_accepted": True}
            if (command, function) == ("file", "regenerate"):
                return {"write_accepted": True}
            raise AssertionError((command, function))

    def test_preflight_and_rollback_multi_model_edit(self):
        args = {"changes": [
            {"kind": "dimension", "model": "left.prt", "name": "d1", "expected": 5, "value": 9},
            {"kind": "dimension", "model": "right.prt", "name": "d1", "expected": 6, "value": 11},
        ]}
        client = self.Creo(fail="right.prt")
        with self.assertRaises(CreosonError) as failure:
            design_variants.apply_plan(client, args)
        self.assertEqual(client.values, {"left.prt": 5.0, "right.prt": 6.0})
        self.assertEqual(client.writes, [("left.prt", 9), ("left.prt", 5)])
        self.assertEqual(failure.exception.details["rollback"]["remaining"], [])
        client = self.Creo()
        args["changes"][1]["expected"] = 4
        with self.assertRaisesRegex(CreosonError, "No changes"):
            design_variants.apply_plan(client, args)
        self.assertEqual(client.writes, [])


class WindchillDownloadTests(unittest.TestCase):
    def test_download_is_verified_and_same_origin_only(self):
        oid = "OR:wt.epm.EPMDocument:123"
        requested = []
        location = "/Windchill/servlet/content"

        def handler(request):
            requested.append(request.url.host)
            if "CADDocuments" in request.url.path:
                return httpx.Response(200, json={"ID": oid, "FileName": "plate.prt", "Version": "A.1",
                    "AllPrimaryContents": [{"FileName": "plate.prt", "URL": {"URL": location}}]})
            return httpx.Response(200, content=b"native part", headers={"Content-Type": "application/octet-stream"})

        with tempfile.TemporaryDirectory() as folder, httpx.Client(
            base_url="https://plm.example/Windchill/servlet/odata/", transport=httpx.MockTransport(handler)
        ) as client:
            directory = Path(folder).resolve()
            staged = windchill.stage_cad_content(client, oid, directory)
            self.assertTrue(staged["file_verified"])
            self.assertEqual((directory / "plate.prt").read_bytes(), b"native part")
            (directory / "plate.prt").unlink()
            location = "https://other.example/download"
            with self.assertRaisesRegex(windchill.WindchillError, "outside"):
                windchill.stage_cad_content(client, oid, directory)
            self.assertEqual(requested, ["plm.example"] * 3)
            self.assertEqual(list(directory.iterdir()), [])
