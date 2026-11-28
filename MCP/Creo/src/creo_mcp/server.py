"""Serve Creo automation tools and an optional native Toolkit tool provider."""

from __future__ import annotations

import argparse
import asyncio
import json
from contextlib import AsyncExitStack
from pathlib import Path

from mcp import ClientSession, types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from . import __version__, creoson_extended, windchill, windchill_workflows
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
) -> Server:
    server = Server("creo-agent-mcp", version=__version__)
    providers = dict(providers or {})
    if native is not None:
        providers = {"legacy": Provider(native), **providers}
    local_tools = {
        tool.name: tool
        for tool in (
            _diagnostic_tool(
                "creo_mcp_status",
                "Check CREOSON connectivity and whether the optional native MCP was initialized. "
                "Use native session status or an active model read for live CAD evidence.",
            ),
            _diagnostic_tool(
                "creo_mcp_capabilities",
                "List tools by backend. Discovery is separate from live Creo session verification.",
            ),
        )
    }
    builtins = {
        **local_tools, **{name: creoson_extended.canonical_tool(entry.tool) for name, entry in TOOLS.items()},
        **creoson_extended.PUBLIC_TOOLS, **windchill.TOOLS, **windchill_workflows.TOOLS,
    }
    native_routes: dict[str, tuple[ClientSession, str, types.Tool]] = {}

    def provider_status() -> dict:
        return {label: {"initialized": provider.session is not None, "error": provider.error}
                for label, provider in providers.items()}

    async def discover_native() -> dict[str, tuple[ClientSession, str, types.Tool]]:
        routes = {}
        for label, provider in providers.items():
            if provider.session is None:
                continue
            try:
                found = await discover(provider.session, label,
                                       set(builtins) | set(creoson_extended.MERGED_ALIASES) | set(routes))
            except Exception as error:
                provider.error = f"Tool discovery failed ({type(error).__name__})."
                continue
            provider.error = None
            routes.update({name: (provider.session, original, tool) for name, (original, tool) in found.items()})
        native_routes.clear()
        native_routes.update(routes)
        return routes

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return [*builtins.values(), *(entry[2] for entry in (await discover_native()).values())]

    @server.call_tool()
    async def call_tool(name: str, arguments: dict) -> types.CallToolResult:
        if name == "creo_mcp_status":
            status = {
                "native_mcp_initialized": any(provider.session is not None for provider in providers.values()),
                "native_providers": provider_status(),
                "windchill_odata_configured": windchill.configured(),
                "creo_configured_major_version": creoson.creo_version,
            }
            try:
                status["creoson_reports_creo_running"] = await asyncio.to_thread(creoson.is_creo_running)
                status["creoson_api_responding"] = True
            except CreosonError as error:
                status["creoson_reports_creo_running"] = None
                status["creoson_api_responding"] = False
                status["creoson_error"] = str(error)
            return _result(status)
        if name == "creo_mcp_capabilities":
            native_tools = await discover_native()
            return _result({
                "tool_count": len(builtins) + len(native_tools),
                "built_in_tool_count": len(builtins),
                "creoson_tools": list(TOOLS),
                "creoson_extended_tools": list(creoson_extended.PUBLIC_TOOLS),
                "creoson_merged_aliases": creoson_extended.MERGED_ALIASES,
                "windchill_tools": [*windchill.TOOLS, *windchill_workflows.TOOLS],
                "windchill_odata_configured": windchill.configured(),
                "native_tools": list(native_tools),
                "native_providers": provider_status(),
                "native_mcp_initialized": any(provider.session is not None for provider in providers.values()),
            })
        if name in TOOLS:
            try:
                if creoson_extended.ADVANCED_OPTIONS in arguments and name in creoson_extended.MERGES:
                    data = await asyncio.to_thread(
                        creoson_extended.execute_advanced, creoson, name, arguments[creoson_extended.ADVANCED_OPTIONS]
                    )
                else:
                    data = await asyncio.to_thread(TOOLS[name].execute, creoson, arguments)
                return _result(data)
            except CreosonError as error:
                return _result({"error": str(error), **error.details}, error=True)
        if name in creoson_extended.TOOLS:
            try:
                execute = (creoson_extended.execute_legacy_alias if name in creoson_extended.MERGED_ALIASES
                           else creoson_extended.execute)
                return _result(await asyncio.to_thread(execute, creoson, name, arguments))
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
        route = native_routes.get(name)
        if route is None:
            route = (await discover_native()).get(name)
        if route is None:
            return _result({"error": f"Unknown tool: {name}"}, error=True)
        session, original, _ = route
        return await session.call_tool(original, arguments)

    return server


async def run(
    creoson_url: str, native_config: Path | None, creo_version: int | None = None,
    provider_configs: dict[str, Path] | None = None,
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
            server = create_server(creoson, native, providers)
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
    asyncio.run(run(options.creoson_url, options.native_config, options.creo_version, providers))


if __name__ == "__main__":
    main()
