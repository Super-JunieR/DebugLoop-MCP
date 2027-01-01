"""Shared stdio host. Importing a service never starts a server or probes a device."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field


@dataclass(frozen=True)
class Tool:
    fn: Callable
    writes: bool = False
    external: bool = False


def serve(name: str, tools: Iterable[Tool]) -> None:
    server = FastMCP(name, log_level="WARNING")
    names = set()
    for tool in tools:
        key = tool.fn.__name__
        if key in names:
            raise RuntimeError(f"Duplicate tool: {key}")
        names.add(key)
        server.add_tool(
            tool.fn,
            annotations=ToolAnnotations(
                readOnlyHint=not tool.writes,
                destructiveHint=False,
                openWorldHint=tool.external,
            ),
        )
    server.run(transport="stdio")


def _describe_limits(schema: dict) -> None:
    # DSH 0.1.x rejects these JSON Schema keywords for the entire tool list.
    # Only change discovery metadata. Pydantic still checks every argument.
    limits = []
    for key in ("minimum", "maximum", "exclusiveMinimum", "minLength", "maxLength"):
        if key in schema:
            limits.append(f"{key}={schema.pop(key)}")
    if limits:
        schema["description"] = "Limits: " + ", ".join(limits)


def argument(**limits):
    return Field(json_schema_extra=_describe_limits, **limits)
