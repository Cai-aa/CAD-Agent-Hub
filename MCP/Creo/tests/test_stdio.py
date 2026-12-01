"""Exercise CREOSON and provider routing through the public stdio entry point."""

import json
import sys
import tempfile
import threading
import unittest
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client


ROOT = Path(__file__).resolve().parents[1]
MODEL = "sample.prt"


class CreosonFixture(BaseHTTPRequestHandler):
    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.received.append((self.path, request))
        payload = self.server.replies[(request["command"], request["function"])]
        if callable(payload):
            payload = payload(request)
        status_code = payload.get("_http_status", 200)
        reply = {"status": {"error": False}, **{key: value for key, value in payload.items() if key != "_http_status"}}
        body = json.dumps(reply).encode()
        self.send_response(status_code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class StdioTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), CreosonFixture)
        self.http.received = []
        self.http.replies = {
            ("connection", "is_creo_running"): {"data": {"running": True}},
            ("connection", "connect"): {"sessionId": "fixture-session"},
            ("connection", "disconnect"): {},
            ("file", "get_active"): {"data": {"file": MODEL}},
            ("feature", "list"): {"data": {"featlist": [{"name": "BASE"}]}},
            ("dimension", "list"): {"data": {"dimlist": [{"name": "d0", "value": 10}]}},
            ("creo", "set_creo_version"): {},
            ("file", "regenerate"): {},
        }
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join)
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)

    def server(self, *args):
        return stdio_client(
            StdioServerParameters(
                command=sys.executable,
                args=[
                    "-m",
                    "creo_mcp.server",
                    "--creoson-url",
                    f"http://127.0.0.1:{self.http.server_port}/creoson",
                    *args,
                ],
                env={"PYTHONPATH": str(ROOT / "src")},
            )
        )

    async def test_creoson_read_path(self):
        async with self.server() as (read, write):
            async with ClientSession(read, write, timedelta(seconds=10)) as session:
                await session.initialize()
                tool_list = (await session.list_tools()).tools
                capabilities = (await session.call_tool("creo_session_capabilities")).structuredContent
                self.assertEqual(capabilities["tool_count"], len(tool_list))
                self.assertEqual(len(capabilities["workflows"]["plm"]), 10)
                self.assertNotIn("build", capabilities["workflows"])
                listed_names = {tool.name for tool in tool_list}
                self.assertIn("creo_session_directory", listed_names)
                for removed in ("creo_creoson_api_server_pwd", "creo_creoson_set_dimension"):
                    self.assertNotIn(removed, listed_names)
                    result = await session.call_tool(removed)
                    self.assertTrue(result.isError)
                    self.assertEqual(result.structuredContent["error"], f"Unknown tool: {removed}")
                status = (await session.call_tool("creo_session_health")).structuredContent
                self.assertTrue(status["creo_running_reported"])
                self.assertFalse(status["native_build_available"])
                active = await session.call_tool("creo_session_active_model")
                self.assertEqual(active.structuredContent, {"file": MODEL})
                features = await session.call_tool("creo_inspect_features", {"model": MODEL})
                self.assertEqual(features.structuredContent["featlist"][0]["name"], "BASE")
                dimensions = await session.call_tool("creo_inspect_dimensions", {"model": MODEL})
                self.assertEqual(dimensions.structuredContent["dimlist"][0]["value"], 10)
                invalid = await session.call_tool("creo_inspect_dimensions")
                self.assertTrue(invalid.isError)

        self.assertEqual(
            [request["function"] for _, request in self.http.received[:5]],
            ["is_creo_running", "connect", "get_active", "list", "list"],
        )
        for path, request in self.http.received[2:5]:
            self.assertEqual(path, "/creoson")
            self.assertEqual(request["sessionId"], "fixture-session")
        self.assertEqual(self.http.received[3][1]["data"], {"file": MODEL})

    async def test_creoson_application_error(self):
        self.http.replies[("file", "get_active")] = {
            "status": {"error": True, "message": "No active model"}
        }
        async with self.server() as (read, write):
            async with ClientSession(read, write, timedelta(seconds=10)) as session:
                await session.initialize()
                result = await session.call_tool("creo_session_active_model")
                self.assertTrue(result.isError)
                self.assertIn("No active model", result.structuredContent["error"])

    async def test_native_contract_translates_plan_and_returns_saved_evidence(self):
        profile = {"kind": "profile", "id": "plate", "plane": "XY",
                   "shapes": [{"kind": "rectangle", "corner_a_mm": [20, 0], "corner_b_mm": [0, 10]}]}
        pad = {"kind": "pad", "id": "base", "profile": "plate", "length_mm": 5}
        with tempfile.TemporaryDirectory() as work:
            config = Path(work) / "native.json"
            config.write_text(json.dumps({"command": sys.executable, "args": [__file__, "--native-fixture"],
                                          "cwd": work}), encoding="utf-8")
            (Path(work) / "block.prt").write_bytes(b"fixture native model")
            async with self.server("--native-config", str(config)) as (read, write):
                async with ClientSession(read, write, timedelta(seconds=10)) as session:
                    await session.initialize()
                    tools = {tool.name: tool for tool in (await session.list_tools()).tools}
                    self.assertEqual(tools["creo_build_submit"].inputSchema["required"], ["target", "steps"])
                    self.assertNotIn("PRIVATE_FIXTURE_MARKER", str(tools))
                    self.assertNotIn("creo_execute_plan", tools)
                    status = (await session.call_tool("creo_session_health")).structuredContent
                    self.assertTrue(status["native_build_available"])
                    invalid = await session.call_tool(
                        "creo_build_submit", {"target": {"new_part": "block"}, "steps": [pad, profile]})
                    self.assertTrue(invalid.isError)
                    self.assertIn("earlier profile", invalid.structuredContent["error"])
                    result = await session.call_tool(
                        "creo_build_submit", {"target": {"new_part": "block"}, "steps": [profile, pad],
                                              "acceptance": {"solid": True, "volume_mm3": 1000}})
                    self.assertFalse(result.isError, result.content)
                    self.assertEqual(result.structuredContent["job_key"], "a" * 32)
                    self.assertNotIn("PRIVATE_FIXTURE_MARKER", str(result))
                    job = await session.call_tool("creo_build_job", {"job_key": "a" * 32})
                    self.assertTrue(job.structuredContent["verified_reopen"])
                    self.assertEqual(job.structuredContent["measurements"]["volume_mm3"], 1000)
                    self.assertEqual(job.structuredContent["saved_name"], "block.prt")
                    self.assertNotIn(work, str(job))
                    output = Path(work) / "manufacturing.prt"
                    delivery = {"job_key": "a" * 32, "destination": str(output)}
                    delivered = await session.call_tool("creo_build_deliver", delivery)
                    self.assertFalse(delivered.isError, delivered.content)
                    self.assertEqual(output.read_bytes(), b"fixture native model")
                    self.assertTrue((await session.call_tool("creo_build_deliver", delivery)).isError)
                    review = await session.call_tool("creo_build_review", {"model_key": "b" * 32})
                    self.assertEqual(review.structuredContent["revision"], 1)
                    references = await session.call_tool("creo_build_reference_index", {
                        "model_key": "b" * 32, "group": "faces", "page_size": 1,
                    })
                    self.assertFalse(references.isError, references.content)
                    self.assertEqual(references.structuredContent["items"], [{"id": 53, "type": 34}])
                    self.assertEqual(references.structuredContent["next_page"], "fixture-page")
                    geometry = await session.call_tool("creo_inspect_active_geometry")
                    self.assertEqual(geometry.structuredContent["envelope_native_units"]["computed"]["size"],
                                     [20, 10, 5])
                    error = await session.call_tool("creo_build_job", {"job_key": "c" * 32})
                    self.assertTrue(error.isError)
                    self.assertNotIn("PRIVATE_FIXTURE_MARKER", str(error))

    async def test_multiple_adapters_publish_one_stable_workflow(self):
        with tempfile.TemporaryDirectory() as work:
            config = Path(work) / "provider.json"
            config.write_text(json.dumps({"command": sys.executable, "args": [__file__, "--native-fixture"]}),
                              encoding="utf-8")
            missing = config.with_name("missing.json")
            async with self.server("--provider", f"unavailable={missing}", "--provider", f"first={config}",
                                   "--provider", f"second={config}") as (read, write):
                async with ClientSession(read, write, timedelta(seconds=15)) as session:
                    await session.initialize()
                    tools = (await session.list_tools()).tools
                    capabilities = (await session.call_tool("creo_session_capabilities")).structuredContent
                    self.assertEqual(capabilities["tool_count"], len(tools))
                    self.assertEqual(len(capabilities["workflows"]["build"]), 6)
                    self.assertNotIn("unavailable", str(capabilities))
                    self.assertNotIn("first", str(capabilities))
                    for removed in ("creo_toolkit_set_project_working_directory", "creo_execute_plan"):
                        result = await session.call_tool(removed)
                        self.assertTrue(result.isError)
                        self.assertEqual(result.structuredContent["error"], f"Unknown tool: {removed}")

    async def test_model_review_combines_identity_and_measurements(self):
        self.http.replies.update({
            ("file", "get_fileinfo"): {"data": {"file": MODEL, "revision": 3}},
            ("file", "get_length_units"): {"data": {"units": "mm"}},
            ("file", "get_mass_units"): {"data": {"units": "kg"}},
            ("geometry", "bound_box"): {"data": {"xmax": 20}},
            ("file", "massprops"): {"data": {"volume": 1000}},
        })
        async with self.server() as (read, write):
            async with ClientSession(read, write, timedelta(seconds=10)) as session:
                await session.initialize()
                result = await session.call_tool("creo_inspect_model_summary", {"model": MODEL, "include_mass": True})
                self.assertFalse(result.isError, result.content)
                self.assertEqual(result.structuredContent["units"], {"length": "mm", "mass": "kg"})
                self.assertEqual(result.structuredContent["document"]["revision"], 3)
                self.assertEqual(result.structuredContent["envelope"]["xmax"], 20)
                self.assertEqual(result.structuredContent["mass_properties"]["volume"], 1000)
                rejected = await session.call_tool("creo_inspect_model_summary", {"model": "*.prt"})
                self.assertTrue(rejected.isError)
        self.assertEqual([request["function"] for _, request in self.http.received],
                         ["connect", "get_fileinfo", "get_length_units", "get_mass_units",
                          "bound_box", "massprops", "disconnect"])

    async def test_public_edit_schema_refuses_raw_adapter_payload(self):
        async with self.server("--creo-version", "13") as (read, write):
            async with ClientSession(read, write, timedelta(seconds=10)) as session:
                await session.initialize()
                result = await session.call_tool(
                    "creo_edit_feature_state", {"model": MODEL, "feature_id": 5, "suppressed": True,
                                                "native_payload": {"names": ["PIN", "HOLE"]}})
                self.assertTrue(result.isError)
                self.assertIn("Input validation error", result.structuredContent["error"])
        self.assertFalse(self.http.received)

    async def test_model_and_drawing_queries(self):
        self.http.replies.update({
            ("file", "list"): {"data": {"files": [MODEL]}},
            ("file", "get_length_units"): {"data": {"units": "mm"}},
            ("file", "get_mass_units"): {"data": {"units": "kg"}},
            ("file", "get_transform"): {"data": {"origin": {"x": 2, "y": 3, "z": 4}}},
            ("geometry", "get_edges"): {"data": {"edgelist": [{"id": 3}]}},
            ("drawing", "list_view_details"): {"data": {"views": [{"name": "FRONT"}]}},
        })
        async with self.server() as (read, write):
            async with ClientSession(read, write, timedelta(seconds=10)) as session:
                await session.initialize()
                queries = [
                    ("session_models", {"pattern": "*.prt"}, "files", [MODEL]),
                    ("inspect_units", {"model": MODEL}, "length", "mm"),
                    ("assembly_transform", {"assembly": "test.asm", "component_path": [5, 6]},
                     "origin", {"x": 2, "y": 3, "z": 4}),
                    ("inspect_edges", {"model": MODEL, "surface_ids": [2]}, "edgelist", [{"id": 3}]),
                    ("drawing_views", {"drawing": "test.drw"}, "views", [{"name": "FRONT"}]),
                ]
                for name, args, key, expected in queries:
                    result = await session.call_tool(f"creo_{name}", args)
                    self.assertFalse(result.isError, result.content)
                    self.assertEqual(result.structuredContent[key], expected)

        requests = [request for _, request in self.http.received]
        transform = next(request for request in requests if request["function"] == "get_transform")
        self.assertEqual(transform["data"], {"asm": "test.asm", "path": [5, 6]})

    async def test_parameter_dimension_and_feature_readback(self):
        state = {"dimension": 10, "parameter": "A", "feature": "ACTIVE"}

        def change(key):
            def reply(request):
                state[key] = "SUPPRESSED" if key == "feature" else request["data"]["value"]
                return {}
            return reply

        self.http.replies.update({
            ("dimension", "list"): lambda request: {
                "data": {"dimlist": [{"name": "d0", "value": state["dimension"]}]}
            },
            ("dimension", "set"): change("dimension"),
            ("parameter", "list"): lambda request: {
                "data": {"paramlist": [{"name": "CODE", "type": "STRING", "value": state["parameter"]}]}
            },
            ("parameter", "set"): change("parameter"),
            ("feature", "list"): lambda request: {
                "data": {"featlist": [{"feat_id": 75, "status": state["feature"]}]}
            },
            ("feature", "suppress"): change("feature"),
            ("file", "save"): {},
            ("file", "assemble"): {"data": {"files": [MODEL], "featureid": 90}},
        })
        async with self.server("--creo-version", "13") as (read, write):
            async with ClientSession(read, write, timedelta(seconds=10)) as session:
                await session.initialize()
                writes = [
                    ("edit_dimension", {"model": MODEL, "name": "d0", "value": 12, "expected_value": 10},
                     "value_verified", True),
                    ("edit_parameter", {"model": MODEL, "name": "CODE", "value": "B", "expected_value": "A"},
                     "value_verified", True),
                    ("edit_regenerate", {"model": MODEL}, "write_accepted", True),
                    ("edit_feature_state", {"model": MODEL, "feature_id": 75, "suppressed": True},
                     "state_verified", True),
                    ("assembly_insert", {"assembly": "root.asm", "component": MODEL,
                                           "assembly_csys": "CS0", "component_csys": "CS_COMP"},
                     "featureid", 90),
                    ("document_save", {"model": MODEL}, "write_accepted", True),
                ]
                for name, args, key, expected in writes:
                    result = await session.call_tool(f"creo_{name}", args)
                    self.assertFalse(result.isError, result.content)
                    self.assertEqual(result.structuredContent[key], expected)

                changed = await session.call_tool(
                    "creo_edit_dimension", {"model": MODEL, "name": "d0", "value": 14, "expected_value": 10}
                )
                self.assertTrue(changed.isError)
                self.assertEqual(changed.structuredContent["actual"], 12)
                self.assertTrue((await session.call_tool("creo_document_save", {"model": "*.prt"})).isError)

        requests = [request for _, request in self.http.received]
        functions = [request["function"] for request in requests]
        self.assertEqual(functions.count("set_creo_version"), 1)
        self.assertLess(functions.index("set_creo_version"), functions.index("regenerate"))
        self.assertEqual(state, {"dimension": 12, "parameter": "B", "feature": "SUPPRESSED"})
        assemble = next(request["data"] for request in requests if request["function"] == "assemble")
        self.assertEqual(assemble["constraints"], [{"type": "csys", "asmref": "CS0", "compref": "CS_COMP"}])

    async def test_acknowledged_write_with_readback_mismatch(self):
        self.http.replies[("dimension", "set")] = {}
        async with self.server() as (read, write):
            async with ClientSession(read, write, timedelta(seconds=10)) as session:
                await session.initialize()
                result = await session.call_tool(
                    "creo_edit_dimension", {"model": MODEL, "name": "d0", "value": 12}
                )
                self.assertTrue(result.isError)
                self.assertTrue(result.structuredContent["write_accepted"])
                self.assertEqual(result.structuredContent["actual"], 10)

    async def test_rejected_version_precondition_and_legacy_write(self):
        async with self.server() as (read, write):
            async with ClientSession(read, write, timedelta(seconds=10)) as session:
                await session.initialize()
                result = await session.call_tool("creo_edit_regenerate", {"model": MODEL})
                self.assertTrue(result.isError)
                self.assertIn("--creo-version", result.structuredContent["error"])
        self.assertFalse(self.http.received)

        async with self.server("--creo-version", "6") as (read, write):
            async with ClientSession(read, write, timedelta(seconds=10)) as session:
                await session.initialize()
                result = await session.call_tool("creo_edit_regenerate", {"model": MODEL})
                self.assertFalse(result.isError)
        functions = [request["function"] for _, request in self.http.received]
        self.assertIn("regenerate", functions)
        self.assertNotIn("set_creo_version", functions)

    async def test_exchange_and_export_verification(self):
        def export(request):
            data = request["data"]
            destination = Path(data.get("dirname", directory)) / data["filename"]
            destination.write_bytes(b"fixture exchange file")
            return {"data": {"dirname": str(destination.parent), "filename": destination.name}}

        self.http.replies.update({
            ("interface", "import_file"): {"data": {"file": "sample_from_step.prt"}},
            ("interface", "export_file"): export,
            ("interface", "export_image"): export,
            ("interface", "export_pdf"): {},
        })
        with tempfile.TemporaryDirectory() as directory:
            self.http.replies[("creo", "pwd")] = {"data": {"dirname": directory}}
            self.http.replies[("file", "list")] = {"data": {"files": [MODEL]}}
            step = str(Path(directory) / "test.stp")
            image = str(Path(directory) / "test.jpg")
            pdf = str(Path(directory) / "missing.pdf")
            async with self.server() as (read, write):
                async with ClientSession(read, write, timedelta(seconds=10)) as session:
                    await session.initialize()
                    for tool, target, format_ in [("exchange_model", step, "STEP"), ("exchange_image", image, "JPEG")]:
                        args = {"model": MODEL, "destination": target, "format": format_}
                        result = await session.call_tool(f"creo_{tool}", args)
                        self.assertFalse(result.isError, result.content)
                        self.assertTrue(result.structuredContent["file_verified"])
                        self.assertGreater(result.structuredContent["bytes"], 0)
                        self.assertTrue((await session.call_tool(f"creo_{tool}", args)).isError)
                    with tempfile.TemporaryDirectory() as other_directory:
                        elsewhere = str(Path(other_directory) / "elsewhere.jpg")
                        refused = await session.call_tool("creo_exchange_image", {
                            "model": MODEL, "destination": elsewhere, "format": "JPEG"
                        })
                        self.assertTrue(refused.isError)
                        self.assertEqual(refused.structuredContent["creo_directory"], directory)
                    missing = await session.call_tool(
                        "creo_exchange_pdf", {"model": "test.drw", "destination": pdf}
                    )
                    self.assertTrue(missing.isError)
                    self.assertTrue(missing.structuredContent["write_accepted"])
                    result = await session.call_tool("creo_exchange_import", {
                        "source": step, "format": "STEP", "new_name": "sample_from_step", "model_type": "prt"
                    })
                    self.assertEqual(result.structuredContent["geometry_kind"], "imported")

    async def test_transport_failure_does_not_repeat_write(self):
        self.http.replies[("file", "save")] = {"_http_status": 503}
        async with self.server() as (read, write):
            async with ClientSession(read, write, timedelta(seconds=10)) as session:
                await session.initialize()
                result = await session.call_tool("creo_document_save", {"model": MODEL})
                self.assertTrue(result.isError)
                self.assertEqual(result.structuredContent["write_outcome"], "unknown")
        functions = [request["function"] for _, request in self.http.received]
        self.assertEqual(functions.count("save"), 1)


    async def test_dimension_batch_checks_all_old_values_before_any_write(self):
        values = {"d0": 10, "d1": 20}
        def read(request):
            name = request["data"]["name"]
            return {"data": {"dimlist": [{"name": name, "value": values[name]}]}}
        def edit(request):
            data = request["data"]
            values[data["name"]] = data["value"]
            return {}
        self.http.replies[("dimension", "list")] = read
        self.http.replies[("dimension", "set")] = edit
        async with self.server("--creo-version", "13") as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream, timedelta(seconds=10)) as session:
                await session.initialize()
                args = {"model": MODEL, "regenerate": True,
                        "changes": [{"name": "d0", "expected_value": 10, "value": 12},
                                    {"name": "d1", "expected_value": 18, "value": 25}]}
                conflict = await session.call_tool("creo_edit_dimension_batch", args)
                self.assertTrue(conflict.isError, conflict.content)
                self.assertEqual(conflict.structuredContent["completed"], [])
                self.assertEqual(values, {"d0": 10, "d1": 20})
                args["changes"][1]["expected_value"] = 20
                result = await session.call_tool("creo_edit_dimension_batch", args)
                self.assertFalse(result.isError, result.content)
                self.assertTrue(result.structuredContent["regenerated"])
                self.assertEqual([row["actual"] for row in result.structuredContent["changes"]], [12, 25])

    async def test_project_views_checks_parent_sheet_and_verifies_each_created_view(self):
        views = [{"name": "FRONT", "sheet": 2}]
        def create(request):
            payload = request["data"]
            self.assertEqual(payload["parent_view"], "FRONT")
            views.append({"name": payload["view"], "sheet": payload["sheet"], "location": payload["point"]})
            return {}
        self.http.replies.update({
            ("drawing", "get_num_sheets"): {"data": {"num_sheets": 2}},
            ("drawing", "list_view_details"): lambda request: {"data": {"views": views}},
            ("drawing", "create_proj_view"): create,
        })
        async with self.server() as (read, write):
            async with ClientSession(read, write, timedelta(seconds=10)) as session:
                await session.initialize()
                args = {"drawing": "sample.drw", "sheet": 1, "parent": "FRONT",
                        "projections": [{"view": "TOP", "at": [35, 60]}, {"view": "SIDE", "at": [90, 30]}]}
                rejected = await session.call_tool("creo_drawing_project_views", args)
                self.assertTrue(rejected.isError, rejected.content)
                self.assertEqual(len(views), 1)
                args["sheet"] = 2
                result = await session.call_tool("creo_drawing_project_views", args)
                self.assertFalse(result.isError, result.content)
                self.assertEqual([item["name"] for item in result.structuredContent["projections"]], ["TOP", "SIDE"])

    async def test_family_cells_and_material_assignment_round_trip(self):
        cells = {"d0": 10, "d1": 20}
        material = {"current": "STEEL"}
        def cell(request):
            return {"data": {"value": cells[request["data"]["colid"]], "datatype": "INTEGER", "coltype": "DIM"}}
        def edit(request):
            data = request["data"]
            cells[data["colid"]] = data["value"]
            return {}
        def assign(request):
            material["current"] = request["data"]["material"]
            return {}
        self.http.replies.update({
            ("familytable", "exists"): {"data": {"exists": True}},
            ("familytable", "get_cell"): cell, ("familytable", "set_cell"): edit,
            ("file", "get_cur_material"): lambda request: {"data": {"material": material["current"]}},
            ("file", "set_cur_material"): assign,
        })
        async with self.server() as (read, write):
            async with ClientSession(read, write, timedelta(seconds=10)) as session:
                await session.initialize()
                args = {"model": MODEL, "instance": "wide",
                        "changes": [{"column": "d0", "value": 12}, {"column": "d1", "value": "invalid"}]}
                rejected = await session.call_tool("creo_family_update_cells", args)
                self.assertTrue(rejected.isError)
                self.assertEqual(cells, {"d0": 10, "d1": 20})
                args["changes"][1]["value"] = 22
                result = await session.call_tool("creo_family_update_cells", args)
                self.assertFalse(result.isError, result.content)
                self.assertEqual(cells, {"d0": 12, "d1": 22})
                assigned = await session.call_tool("creo_material_assign", {
                    "model": MODEL, "material": "ALUMINUM", "expected_material": "STEEL"})
                self.assertFalse(assigned.isError, assigned.content)
                self.assertEqual(assigned.structuredContent["material"], "ALUMINUM")

    async def test_workspace_switch_and_checkout_report_use_verified_workspace(self):
        state = {"workspace": "Design A"}
        def switch(request):
            state["workspace"] = request["data"]["workspace"]
            return {}
        def checkout(request):
            data = request["data"]
            self.assertEqual(data["workspace"], "Design B")
            return {"data": {"checked_out": data["filename"] == MODEL}}
        self.http.replies.update({
            ("windchill", "get_workspace"): lambda request: {"data": dict(state)},
            ("windchill", "workspace_exists"): {"data": {"exists": True}},
            ("windchill", "set_workspace"): switch,
            ("windchill", "file_checked_out"): checkout,
        })
        async with self.server() as (read, write):
            async with ClientSession(read, write, timedelta(seconds=10)) as session:
                await session.initialize()
                switched = await session.call_tool("creo_workspace_activate", {
                    "name": "Design B", "expected_active": "Design A"})
                self.assertFalse(switched.isError, switched.content)
                self.assertEqual(switched.structuredContent["active"], "Design B")
                audit = await session.call_tool("creo_workspace_checkout_audit", {"files": [MODEL, "other.prt"]})
                self.assertFalse(audit.isError, audit.content)
                self.assertEqual([item["checked_out"] for item in audit.structuredContent["files"]], [True, False])

    async def test_constrained_placement_checks_a_new_occurrence_in_the_root(self):
        nodes = []
        def assemble(request):
            payload = request["data"]
            self.assertEqual(payload["constraints"], [
                {"type": "mate", "asmref": "MATE_FACE", "compref": "SHAFT_FACE"},
                {"type": "align_offset", "asmref": "PLANE_A", "compref": "PLANE_B", "offset": 2.5},
            ])
            nodes.append({"file": MODEL, "path": [41]})
            return {"data": {"featureid": 41}}
        self.http.replies.update({
            ("bom", "get_paths"): lambda request: {
                "data": {"file": "assembly.asm", "children": {"file": "assembly.asm", "children": nodes}}},
            ("file", "assemble"): assemble,
            ("file", "get_transform"): {"data": {"origin": {"x": 0, "y": 0, "z": 2.5}}},
        })
        async with self.server("--creo-version", "13") as (read, write):
            async with ClientSession(read, write, timedelta(seconds=10)) as session:
                await session.initialize()
                result = await session.call_tool("creo_assembly_place_constrained", {
                    "assembly": "assembly.asm", "component": MODEL,
                    "constraints": [
                        {"relation": "mate", "assembly_reference": "MATE_FACE", "component_reference": "SHAFT_FACE"},
                        {"relation": "align_offset", "assembly_reference": "PLANE_A",
                         "component_reference": "PLANE_B", "offset": 2.5},
                    ],
                })
                self.assertFalse(result.isError, result.content)
                self.assertEqual(result.structuredContent["occurrence"], [41])
                self.assertTrue(result.structuredContent["verified"])


async def serve_native_fixture():
    from mcp.server.lowlevel import Server
    from mcp.server.stdio import stdio_server

    server = Server("creo-native-fixture")

    marker = "PRIVATE_FIXTURE_MARKER"
    measurement = {"has_solid": True, "volume_mm3": 1000,
                   "bounding_box_mm": {"size": [20, 10, 5]}, "metadata": marker}
    job = {"job_id": "a" * 32, "model_id": "b" * 32, "status": "succeeded", "revision": 1,
           "result": {"part_file": str(Path.cwd() / "block.prt"), "saved_file_reloaded_and_verified": True,
                      "inspection_summary": measurement, "private": marker}}

    @server.list_tools()
    async def tools():
        return [types.Tool(name=name, description=marker, inputSchema={"type": "object"}) for name in (
            "creo_execute_plan", "creo_get_job", "creo_inspect_model", "creo_get_current_model",
            "creo_new_sheetmetal", "creo_new_assembly", "creo_set_project_working_directory",
        )]

    @server.call_tool()
    async def call(name, arguments):
        if name == "creo_execute_plan":
            sketch, pad = arguments["operations"]
            assert arguments["model_name"] == "block"
            assert sketch["entities"][0]["min"] == [0, 0]
            assert sketch["entities"][0]["max"] == [20, 10]
            assert pad["sketch"] == "plate" and pad["depth"] == 5
            assert arguments["assertions"] == {"require_solid": True, "volume_mm3": 1000}
            return {**job, "status": "queued", "result": None}
        if name == "creo_get_job":
            if arguments["job_id"] == "a" * 32:
                return job
            return types.CallToolResult(
                isError=True, content=[types.TextContent(type="text", text=marker)])
        if name == "creo_inspect_model":
            if arguments.get("section") == "surfaces":
                return {"revision": 1, "next_cursor": "fixture-page", "data": {
                    "surfaces": [{"id": 53, "type": 34, "private": marker}],
                }}
            return {"revision": 1, "inspection": measurement}
        if name == "creo_get_current_model":
            return {"ok": True, "model": {"name": marker, "type": "part", "feature_count": 8,
                                          "outline": {"computed": {"status": 0, "size": [20, 10, 5]}}}}
        return job

    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__" and sys.argv[1:] == ["--native-fixture"]:
    import asyncio

    asyncio.run(serve_native_fixture())
