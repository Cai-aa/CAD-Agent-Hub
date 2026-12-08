"""Serve the CAD-Agent-Hub Creo interface over MCP stdio."""

from __future__ import annotations

import argparse
import asyncio
import json
from contextlib import AsyncExitStack
from pathlib import Path

from jsonschema import ValidationError, validate
from mcp import ClientSession, types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from . import __version__, native as native_tools, windchill, windchill_workflows
from . import (
    assembly_workflows, design_variants, document_workflows, drawing_workflows, exchange_workflows, geometry_toolkit,
    model_workflows, modeling_toolkit, native_extensions, session_modeling,
    skeleton_tools,
    variant_workflows, workspace_workflows,
)
from .catalog import TOOLS, schema
from .creoson import CreosonClient, CreosonError
from .providers import Provider, discover, parse_provider, start_provider


def _diagnostic_tool(name: str, description: str) -> types.Tool:
    return types.Tool(
        name=name,
        description=description,
        inputSchema=schema({}),
        annotations=types.ToolAnnotations(readOnlyHint=True),
    )


def _result(data: dict, *, error: bool = False) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=json.dumps(data, ensure_ascii=False))],
        structuredContent=data,
        isError=error,
    )


def create_server(
    creoson: CreosonClient, native: ClientSession | None = None,
    providers: dict[str, Provider] | None = None,
    skeleton_runner: Path | None = None,
) -> Server:
    server = Server("creo-agent-mcp", version=__version__)
    providers = dict(providers or {})
    if native is not None:
        providers = {"legacy": Provider(native), **providers}
    local_tools = {
        tool.name: tool
        for tool in (
            _diagnostic_tool(
                "creo_session_health",
                "Check whether the primary Creo connection responds and which optional functions are configured.",
            ),
            _diagnostic_tool(
                "creo_session_capabilities",
                "List available Creo tools grouped by workflow.",
            ),
        )
    }
    session_tools = {
        **TOOLS, **assembly_workflows.TOOLS, **drawing_workflows.TOOLS, **document_workflows.TOOLS,
        **exchange_workflows.TOOLS, **design_variants.TOOLS,
        **model_workflows.TOOLS, **variant_workflows.TOOLS, **workspace_workflows.TOOLS,
        **skeleton_tools.tools(skeleton_runner),
        **geometry_toolkit.tools(skeleton_runner),
        **modeling_toolkit.tools(skeleton_runner),
    }
    builtins = {
        **local_tools, **{name: entry.tool for name, entry in session_tools.items()},
        **windchill.TOOLS, **windchill_workflows.TOOLS,
    }
    optional_tools = {**native_tools.TOOLS, **native_extensions.TOOLS, **session_modeling.TOOLS}
    discovery_lock = asyncio.Lock()
    routes: dict[str, native_tools.Adapter] | None = None

    async def discover_native() -> dict[str, native_tools.Adapter]:
        nonlocal routes
        async with discovery_lock:
            if routes is not None:
                return routes
            found = {}
            for provider in providers.values():
                if provider.session is None:
                    continue
                try:
                    available = await discover(provider.session)
                except Exception:
                    continue
                adapter = native_tools.Adapter(provider.session, available)
                if native_tools.JOB_OPS <= available and "creo_build_submit" not in found:
                    for name in native_tools.BUILD_TOOLS:
                        found[name] = adapter
                    if set(native_tools.START_OPS.values()) <= available:
                        found["creo_build_start_document"] = adapter
                    if native_tools.ATTACH_OP in available:
                        found["creo_assembly_insert_snapshot"] = adapter
                    if native_tools.LIBRARY_OP in available:
                        for name in native_tools.LIBRARY_TOOLS:
                            found[name] = adapter
                    for name, route in native_extensions.TOOL_ROUTES.items():
                        companion = {"creo_build_deliver_export": "creo_export_model",
                                     "creo_document_review_editable_copy": "creo_adopt_file"}.get(name)
                        if route.operation in available and (companion is None or companion in available):
                            found[name] = adapter
                if native_tools.LIVE_OP in available:
                    found.setdefault("creo_inspect_active_geometry", adapter)
                for name, route in session_modeling.TOOL_ROUTES.items():
                    if set(route.required_operations) <= available:
                        found.setdefault(name, adapter)
            routes = found
            return routes

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return [*builtins.values(), *(optional_tools[name] for name in await discover_native())]

    @server.call_tool(validate_input=False)
    async def call_tool(name: str, arguments: dict) -> types.CallToolResult:
        tool = builtins.get(name) or optional_tools.get(name)
        if tool is None:
            return _result({"error": f"Unknown tool: {name}"}, error=True)
        if name in optional_tools and name not in await discover_native():
            return _result({"error": f"Tool unavailable in this Creo connection: {name}"}, error=True)
        try:
            validate(arguments, tool.inputSchema)
        except ValidationError as error:
            return _result({"error": f"Input validation error: {error.message}"}, error=True)
        if name == "creo_session_health":
            routes = await discover_native()
            status = {
                "native_build_available": "creo_build_submit" in routes,
                "active_geometry_available": "creo_inspect_active_geometry" in routes,
                "native_skeleton_available": "creo_assembly_create_skeleton" in session_tools,
                "native_modeling_available": "creo_extrude_feature" in session_tools,
                "plm_configured": windchill.configured(),
                "configured_creo_major_version": creoson.creo_version,
            }
            try:
                status["creo_running_reported"] = await asyncio.to_thread(creoson.is_creo_running)
                status["session_api_responding"] = True
            except CreosonError:
                status["creo_running_reported"] = None
                status["session_api_responding"] = False
            return _result(status)
        if name == "creo_session_capabilities":
            groups: dict[str, list[str]] = {}
            for name in sorted([*builtins, *await discover_native()]):
                group = name.split("_", 2)[1]
                groups.setdefault(group, []).append(name)
            return _result({"tool_count": sum(map(len, groups.values())), "workflows": groups,
                            "plm_configured": windchill.configured()})
        if name in session_tools:
            try:
                return _result(await asyncio.to_thread(session_tools[name].execute, creoson, arguments))
            except CreosonError as error:
                return _result({"error": str(error), **error.details}, error=True)
        if name in windchill.TOOLS:
            try:
                return _result(await asyncio.to_thread(windchill.execute, name, arguments))
            except windchill.WindchillError as error:
                return _result({"error": str(error)}, error=True)
        if name in windchill_workflows.TOOLS:
            try:
                data = await asyncio.to_thread(windchill_workflows.execute, creoson, name, arguments)
                return _result(data)
            except (CreosonError, windchill.WindchillError) as error:
                return _result({"error": str(error), **getattr(error, "details", {})}, error=True)
        adapter = (await discover_native())[name]
        try:
            if name in native_extensions.TOOLS:
                return _result(await native_extensions.execute(name, arguments, adapter))
            if name in session_modeling.TOOLS:
                return _result(await session_modeling.execute(name, arguments, adapter))
            return _result(await native_tools.execute(name, arguments, adapter))
        except native_tools.NativeError as error:
            return _result({"error": str(error), **error.details}, error=True)

    return server


async def run(
    creoson_url: str, native_config: Path | None, creo_version: int | None = None,
    provider_configs: dict[str, Path] | None = None,
    skeleton_runner: Path | None = None,
) -> None:
    creoson = CreosonClient(creoson_url, creo_version=creo_version)
    try:
        async with AsyncExitStack() as stack:
            native = None
            if native_config is not None:
                native = await start_provider(stack, native_config)
            providers = {}
            for label, path in (provider_configs or {}).items():
                try:
                    providers[label] = Provider(await start_provider(stack, path))
                except Exception as error:
                    providers[label] = Provider(error=f"Provider startup failed ({type(error).__name__}).")
            server = create_server(creoson, native, providers, skeleton_runner)
            async with stdio_server() as (read, write):
                await server.run(read, write, server.create_initialization_options())
    finally:
        creoson.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--creoson-url", default="http://127.0.0.1:9056/creoson")
    parser.add_argument("--native-config", type=Path, help="Local JSON stdio launch config for a Toolkit MCP")
    parser.add_argument("--provider", action="append", default=[], metavar="NAME=PATH",
                        help="Add a named stdio provider from a local JSON launch config (repeatable)")
    parser.add_argument("--creo-version", type=int, help="Connected Creo major version for CREOSON operations")
    parser.add_argument("--toolkit-skeleton-helper", type=Path, help="Path to the local Creo Toolkit skeleton executable")
    options = parser.parse_args()
    if options.creo_version is not None and options.creo_version < 1:
        parser.error("--creo-version must be a positive major version")
    providers = {}
    for value in options.provider:
        try:
            label, path = parse_provider(value)
        except ValueError as error:
            parser.error(str(error))
        if label in providers:
            parser.error(f"Duplicate provider name: {label}")
        providers[label] = path
    runner = options.toolkit_skeleton_helper or skeleton_tools.default_runner()
    if runner is not None:
        runner = runner.resolve()
        if not runner.is_file():
            parser.error("--toolkit-skeleton-helper must be an existing executable")
    asyncio.run(run(options.creoson_url, options.native_config, options.creo_version, providers, runner))


if __name__ == "__main__":
    main()
