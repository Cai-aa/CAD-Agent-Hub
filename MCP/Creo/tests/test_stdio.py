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
                self.assertEqual(len(tool_list), 177)
                capabilities = (await session.call_tool("creo_mcp_capabilities")).structuredContent
                self.assertEqual(capabilities["tool_count"], 177)
                self.assertEqual(len(capabilities["creoson_extended_tools"]), 126)
                merged = capabilities["creoson_merged_aliases"]
                self.assertEqual(len(merged), 26)
                listed_names = {tool.name for tool in tool_list}
                self.assertTrue(listed_names.isdisjoint(merged))
                self.assertTrue(set(merged.values()).issubset(listed_names))
                removed = "creo_creoson_api_server_pwd"
                self.assertNotIn(removed, listed_names)
                result = await session.call_tool(removed)
                self.assertTrue(result.isError)
                self.assertEqual(result.structuredContent["error"], f"Unknown tool: {removed}")
                self.assertEqual(len(capabilities["windchill_tools"]), 7)
                self.assertEqual(capabilities["native_tools"], [])
                status = (await session.call_tool("creo_mcp_status")).structuredContent
                self.assertTrue(status["creoson_reports_creo_running"])
                self.assertFalse(status["native_mcp_initialized"])
                active = await session.call_tool("creo_creoson_active_model")
                self.assertEqual(active.structuredContent, {"file": MODEL})
                features = await session.call_tool("creo_creoson_features", {"model": MODEL})
                self.assertEqual(features.structuredContent["featlist"][0]["name"], "BASE")
                dimensions = await session.call_tool("creo_creoson_dimensions", {"model": MODEL})
                self.assertEqual(dimensions.structuredContent["dimlist"][0]["value"], 10)
                invalid = await session.call_tool("creo_creoson_dimensions")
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
                result = await session.call_tool("creo_creoson_active_model")
                self.assertTrue(result.isError)
                self.assertIn("No active model", result.structuredContent["error"])

    async def test_native_provider_schema_and_result(self):
        with tempfile.TemporaryDirectory() as work:
            config = Path(work) / "native.json"
            config.write_text(
                json.dumps({"command": sys.executable, "args": [__file__, "--native-fixture"]}),
                encoding="utf-8",
            )
            async with self.server("--native-config", str(config)) as (read, write):
                async with ClientSession(read, write, timedelta(seconds=10)) as session:
                    await session.initialize()
                    tools = {tool.name: tool for tool in (await session.list_tools()).tools}
                    self.assertEqual(len(tools), 179)
                    self.assertIn("part_name", tools["creo_new_part"].inputSchema["required"])
                    status = (await session.call_tool("creo_mcp_status")).structuredContent
                    self.assertTrue(status["native_mcp_initialized"])
                    capabilities = (await session.call_tool("creo_mcp_capabilities")).structuredContent
                    self.assertEqual(capabilities["native_tools"], ["creo_new_part", "creo_native_error"])
                    result = await session.call_tool("creo_new_part", {"part_name": "sample"})
                    self.assertFalse(result.isError)
                    self.assertEqual(result.structuredContent, {"part_name": "sample", "fixture": True})
                    error = await session.call_tool("creo_native_error")
                    self.assertTrue(error.isError)
                    self.assertEqual(error.content[0].text, "fixture native refusal")

    async def test_multiple_named_providers_and_missing_config(self):
        with tempfile.TemporaryDirectory() as work:
            config = Path(work) / "provider.json"
            config.write_text(json.dumps({"command": sys.executable, "args": [__file__, "--native-fixture"]}),
                              encoding="utf-8")
            missing = config.with_name("missing.json")
            async with self.server("--provider", f"unavailable={missing}", "--provider", f"modeling={config}",
                                   "--provider", f"toolkit={config}") as (read, write):
                async with ClientSession(read, write, timedelta(seconds=15)) as session:
                    await session.initialize()
                    capabilities = (await session.call_tool("creo_mcp_capabilities")).structuredContent
                    self.assertEqual(capabilities["tool_count"], 181)
                    self.assertFalse(capabilities["native_providers"]["unavailable"]["initialized"])
                    for label in ("modeling", "toolkit"):
                        self.assertTrue(capabilities["native_providers"][label]["initialized"])
                        result = await session.call_tool(f"creo_{label}_new_part", {"part_name": label})
                        self.assertEqual(result.structuredContent, {"part_name": label, "fixture": True})
                    removed = "creo_toolkit_set_project_working_directory"
                    self.assertNotIn(removed, capabilities["native_tools"])
                    result = await session.call_tool(removed)
                    self.assertTrue(result.isError)
                    self.assertEqual(result.structuredContent["error"], f"Unknown tool: {removed}")

    async def test_extended_creoson_schema_and_routing(self):
        self.http.replies[("file", "get_accuracy")] = {"data": {"accuracy": 0.001}}
        self.http.replies[("file", "assemble")] = {}
        async with self.server("--creo-version", "13") as (read, write):
            async with ClientSession(read, write, timedelta(seconds=10)) as session:
                await session.initialize()
                accuracy = await session.call_tool("creo_creoson_api_file_get_accuracy", {"file": MODEL})
                self.assertEqual(accuracy.structuredContent, {"accuracy": 0.001})
                bad_deletion = await session.call_tool("creo_creoson_api_creo_delete_files", {"filenames": []})
                self.assertTrue(bad_deletion.isError)
                placement = {"file": MODEL, "into_asm": "gearbox.asm", "constraints": [{"type": "csys"}]}
                assembly = await session.call_tool("creo_creoson_assemble_component", {"creoson_options": placement})
                self.assertEqual(assembly.structuredContent, {"write_accepted": True})
        self.assertEqual([request["function"] for _, request in self.http.received],
                         ["connect", "get_accuracy", "set_creo_version", "assemble", "disconnect"])
        self.assertEqual(self.http.received[3][1]["data"], placement)

    async def test_merged_tool_accepts_one_request_mode_and_preserves_legacy_alias(self):
        self.http.replies[("feature", "suppress")] = {}
        self.http.replies[("feature", "resume")] = {}
        payload = {"file": MODEL, "names": ["PIN", "HOLE"], "with_children": True}
        async with self.server("--creo-version", "13") as (read, write):
            async with ClientSession(read, write, timedelta(seconds=10)) as session:
                await session.initialize()
                for data in (
                    {"model": MODEL, "creoson_options": {"suppress": payload}},
                    {"creoson_options": {"suppress": payload, "resume": payload}},
                    {"creoson_options": {"suppress": {"names": "PIN"}}},
                ):
                    result = await session.call_tool("creo_creoson_set_feature_state", data)
                    self.assertTrue(result.isError)
                bad_alias = await session.call_tool("creo_creoson_api_feature_resume", {"names": "PIN"})
                self.assertTrue(bad_alias.isError)
                self.assertIn("Input validation error", bad_alias.structuredContent["error"])
                merged = await session.call_tool("creo_creoson_set_feature_state", {"creoson_options": {"suppress": payload}})
                legacy = await session.call_tool("creo_creoson_api_feature_resume", payload)
                self.assertEqual(merged.structuredContent, {"write_accepted": True})
                self.assertEqual(legacy.structuredContent, {"write_accepted": True})
        self.assertEqual([request["function"] for _, request in self.http.received],
                         ["connect", "set_creo_version", "suppress", "resume", "disconnect"])
        for _, request in self.http.received[2:4]:
            self.assertEqual(request["data"], payload)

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
                    ("list_models", {"pattern": "*.prt"}, "files", [MODEL]),
                    ("model_units", {"model": MODEL}, "length", "mm"),
                    ("component_transform", {"assembly": "test.asm", "component_path": [5, 6]},
                     "origin", {"x": 2, "y": 3, "z": 4}),
                    ("edges", {"model": MODEL, "surface_ids": [2]}, "edgelist", [{"id": 3}]),
                    ("drawing_views", {"drawing": "test.drw"}, "views", [{"name": "FRONT"}]),
                ]
                for name, args, key, expected in queries:
                    result = await session.call_tool(f"creo_creoson_{name}", args)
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
                    ("set_dimension", {"model": MODEL, "name": "d0", "value": 12, "expected_value": 10},
                     "value_verified", True),
                    ("set_parameter", {"model": MODEL, "name": "CODE", "value": "B", "expected_value": "A"},
                     "value_verified", True),
                    ("regenerate_model", {"model": MODEL}, "write_accepted", True),
                    ("set_feature_state", {"model": MODEL, "feature_id": 75, "suppressed": True},
                     "state_verified", True),
                    ("assemble_component", {"assembly": "root.asm", "component": MODEL,
                                           "assembly_csys": "CS0", "component_csys": "CS_COMP"},
                     "featureid", 90),
                    ("save_model", {"model": MODEL}, "write_accepted", True),
                ]
                for name, args, key, expected in writes:
                    result = await session.call_tool(f"creo_creoson_{name}", args)
                    self.assertFalse(result.isError, result.content)
                    self.assertEqual(result.structuredContent[key], expected)

                changed = await session.call_tool(
                    "creo_creoson_set_dimension", {"model": MODEL, "name": "d0", "value": 14, "expected_value": 10}
                )
                self.assertTrue(changed.isError)
                self.assertEqual(changed.structuredContent["actual"], 12)
                self.assertTrue((await session.call_tool("creo_creoson_save_model", {"model": "*.prt"})).isError)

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
                    "creo_creoson_set_dimension", {"model": MODEL, "name": "d0", "value": 12}
                )
                self.assertTrue(result.isError)
                self.assertTrue(result.structuredContent["write_accepted"])
                self.assertEqual(result.structuredContent["actual"], 10)

    async def test_rejected_version_precondition_and_legacy_write(self):
        async with self.server() as (read, write):
            async with ClientSession(read, write, timedelta(seconds=10)) as session:
                await session.initialize()
                result = await session.call_tool("creo_creoson_regenerate_model", {"model": MODEL})
                self.assertTrue(result.isError)
                self.assertIn("--creo-version", result.structuredContent["error"])
        self.assertFalse(self.http.received)

        async with self.server("--creo-version", "6") as (read, write):
            async with ClientSession(read, write, timedelta(seconds=10)) as session:
                await session.initialize()
                result = await session.call_tool("creo_creoson_regenerate_model", {"model": MODEL})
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
                    for tool, target, format_ in [("export_model", step, "STEP"), ("export_image", image, "JPEG")]:
                        args = {"model": MODEL, "destination": target, "format": format_}
                        result = await session.call_tool(f"creo_creoson_{tool}", args)
                        self.assertFalse(result.isError, result.content)
                        self.assertTrue(result.structuredContent["file_verified"])
                        self.assertGreater(result.structuredContent["bytes"], 0)
                        self.assertTrue((await session.call_tool(f"creo_creoson_{tool}", args)).isError)
                    with tempfile.TemporaryDirectory() as other_directory:
                        elsewhere = str(Path(other_directory) / "elsewhere.jpg")
                        refused = await session.call_tool("creo_creoson_export_image", {
                            "model": MODEL, "destination": elsewhere, "format": "JPEG"
                        })
                        self.assertTrue(refused.isError)
                        self.assertEqual(refused.structuredContent["creo_directory"], directory)
                    missing = await session.call_tool(
                        "creo_creoson_export_drawing_pdf", {"model": "test.drw", "destination": pdf}
                    )
                    self.assertTrue(missing.isError)
                    self.assertTrue(missing.structuredContent["write_accepted"])
                    result = await session.call_tool("creo_creoson_import_model", {
                        "source": step, "format": "STEP", "new_name": "sample_from_step", "model_type": "prt"
                    })
                    self.assertEqual(result.structuredContent["geometry_kind"], "imported")

    async def test_transport_failure_does_not_repeat_write(self):
        self.http.replies[("file", "save")] = {"_http_status": 503}
        async with self.server() as (read, write):
            async with ClientSession(read, write, timedelta(seconds=10)) as session:
                await session.initialize()
                result = await session.call_tool("creo_creoson_save_model", {"model": MODEL})
                self.assertTrue(result.isError)
                self.assertEqual(result.structuredContent["write_outcome"], "unknown")
        functions = [request["function"] for _, request in self.http.received]
        self.assertEqual(functions.count("save"), 1)


async def serve_native_fixture():
    from mcp.server.lowlevel import Server
    from mcp.server.stdio import stdio_server

    server = Server("creo-native-fixture")

    @server.list_tools()
    async def tools():
        return [
            types.Tool(
                name="creo_new_part",
                inputSchema={
                    "type": "object",
                    "properties": {"part_name": {"type": "string"}},
                    "required": ["part_name"],
                },
            ),
            types.Tool(name="creo_native_error", inputSchema={"type": "object"}),
            types.Tool(name="creo_set_project_working_directory", inputSchema={"type": "object"}),
        ]

    @server.call_tool()
    async def call(name, arguments):
        if name == "creo_native_error":
            return types.CallToolResult(
                isError=True, content=[types.TextContent(type="text", text="fixture native refusal")]
            )
        return {**arguments, "fixture": True}

    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__" and sys.argv[1:] == ["--native-fixture"]:
    import asyncio

    asyncio.run(serve_native_fixture())
