"""Discover and route optional stdio MCP providers for native Creo operations."""

from __future__ import annotations

import re
from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client


@dataclass
class Provider:
    session: ClientSession | None = None
    error: str | None = None


def parse_provider(value: str) -> tuple[str, Path]:
    label, separator, path = value.partition("=")
    if not separator or not path or re.fullmatch(r"[a-z][a-z0-9_]{0,15}", label) is None:
        raise ValueError("Use --provider NAME=PATH with a lowercase provider name.")
    if label in {"legacy", "creoson", "windchill", "mcp"}:
        raise ValueError(f"The provider name {label} is reserved.")
    return label, Path(path)


async def start_provider(stack: AsyncExitStack, path: Path) -> ClientSession:
    parameters = StdioServerParameters.model_validate_json(path.read_text(encoding="utf-8-sig"))
    async with AsyncExitStack() as child:
        read, write = await child.enter_async_context(stdio_client(parameters))
        session = await child.enter_async_context(
            ClientSession(read, write, read_timeout_seconds=timedelta(seconds=180))
        )
        await session.initialize()
        await stack.enter_async_context(child.pop_all())
    return session


async def discover(session: ClientSession) -> set[str]:
    tools = set()
    cursor = None
    seen_cursors = set()
    while True:
        page = await session.list_tools(params=types.PaginatedRequestParams(cursor=cursor) if cursor else None)
        tools.update(tool.name for tool in page.tools)
        cursor = page.nextCursor
        if cursor is None:
            return tools
        if cursor in seen_cursors:
            raise ValueError("The adapter returned a repeated tool-list cursor.")
        seen_cursors.add(cursor)
