import asyncio
import json
import os
import sys
import time
from pathlib import Path

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import CallToolResult, TextContent, Tool

from mcp_adf import audit, schemas
from mcp_adf import tools as adf_tools

_REQUIRED = ("ADF_SUBSCRIPTION_ID", "ADF_RESOURCE_GROUP", "ADF_FACTORY_NAME")
if _missing := [k for k in _REQUIRED if not os.environ.get(k)]:
    sys.exit(f"adf-mcp: missing required environment variables: {', '.join(_missing)}")

_CREDS = {
    # Optional: without all three, auth falls back to DefaultAzureCredential.
    "tenant_id": os.environ.get("ADF_TENANT_ID"),
    "client_id": os.environ.get("ADF_CLIENT_ID"),
    "client_secret": os.environ.get("ADF_CLIENT_SECRET"),
    "subscription_id": os.environ["ADF_SUBSCRIPTION_ID"],
    "resource_group": os.environ["ADF_RESOURCE_GROUP"],
    "factory_name": os.environ["ADF_FACTORY_NAME"],
}

# Workflow guidance (diagnose -> propose -> execute -> verify -> undo), sent to the client
# on connect so every user gets it without pasting project instructions.
_INSTRUCTIONS = Path(__file__).with_name("instructions.md").read_text(encoding="utf-8")

server = Server("adf", instructions=_INSTRUCTIONS)

# ADF_MCP_READ_ONLY=1 hides every mutating tool, for pointing the server at prod safely.
_READ_ONLY = os.environ.get("ADF_MCP_READ_ONLY", "").lower() in ("1", "true", "yes")
_TOOLS = [t for t in schemas.TOOLS if t.annotations.readOnlyHint or not _READ_ONLY]

_TOOL_MAP = adf_tools.TOOL_REGISTRY
_ANNOTATIONS = {t.name: t.annotations for t in _TOOLS}


@server.list_tools()
async def list_tools() -> list[Tool]:
    return _TOOLS


def _log_call_best_effort(*args, **kwargs) -> None:
    """
    Audit logging must never affect the outcome the caller sees. If logging itself fails
    (disk error, a non-JSON-serializable value in `result`, etc.), that failure is swallowed
    here rather than propagating — otherwise a logging fault after a mutating call already
    succeeded would raise back to the caller, making Claude believe the mutation failed and
    potentially retry an already-applied irreversible operation.
    """
    try:
        audit.log_call(*args, **kwargs)
    except Exception as log_exc:
        print(f"[mcp_adf] audit logging failed (tool result unaffected): {log_exc}", file=sys.stderr)


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> CallToolResult:
    fn = _TOOL_MAP.get(name)
    if fn is None or name not in _ANNOTATIONS:
        raise ValueError(f"Unknown tool: {name}")
    loop = asyncio.get_running_loop()
    # Server config wins: a caller-supplied key must never redirect credentials or factory.
    merged = {**arguments, **_CREDS}
    mutating = not _ANNOTATIONS[name].readOnlyHint
    start = time.monotonic()
    try:
        result = await loop.run_in_executor(None, lambda: fn(**merged))
    except Exception as exc:
        _log_call_best_effort(name, arguments, mutating=mutating,duration_ms=(time.monotonic() - start) * 1000, error=exc)
        raise
    # Many tool functions signal a blocked write or a required human confirmation (e.g. the
    # pre-delete rollback gate) by returning an {"error": ...}/{"requires_confirmation": ...}
    # dict rather than raising — without this check those outcomes look identical to a real
    # success at the protocol level (isError=False), which a non-content-sniffing caller
    # (or the audit log) can't tell apart from an actual mutation having happened.
    blocked = isinstance(result, dict) and "error" in result
    requires_confirmation = isinstance(result, dict) and result.get("requires_confirmation") is True
    _log_call_best_effort(
        name, arguments, mutating=mutating, duration_ms=(time.monotonic() - start) * 1000,
        result=result, blocked=blocked, requires_confirmation=requires_confirmation,
    )
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(result))],
        isError=blocked or requires_confirmation,
    )


async def run():
    async with stdio_server() as streams:
        await server.run(*streams, server.create_initialization_options())


def main() -> None:
    asyncio.run(run())


if __name__ == "__main__":
    main()
