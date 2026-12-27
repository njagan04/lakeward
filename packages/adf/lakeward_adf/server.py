import argparse
import asyncio
import importlib
import json
import os
import sys
import threading
import time
from pathlib import Path

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import CallToolResult, TextContent, Tool

from lakeward_adf import audit, schemas, tool_search

# Auth is the ambient Azure login (auth.get_credential). No tool takes credentials, so a
# caller can't pass any: an unknown argument is rejected before the tool runs.

# Workflow guidance (diagnose -> propose -> execute -> verify -> undo), sent to the client
# on connect so every user gets it without pasting project instructions.
_INSTRUCTIONS = Path(__file__).with_name("instructions.md").read_text(encoding="utf-8")

server = Server("adf", instructions=_INSTRUCTIONS)


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").lower() in ("1", "true", "yes")


def _select_tools(read_only: bool, search: bool = False) -> None:
    """
    Read-only is the default: write tools are hidden and rejected unless the server is
    started with --allow-writes or ADF_MCP_ALLOW_WRITES=1. --read-only / ADF_MCP_READ_ONLY=1
    always wins, so a read-only deployment can't be opened up by one extra variable.
    With `search`, clients see the search tools instead of these (see tool_search).
    """
    global _TOOLS, _ANNOTATIONS, _SEARCH
    _TOOLS = [t for t in schemas.TOOLS if t.annotations.readOnlyHint or not read_only]
    _ANNOTATIONS = {t.name: t.annotations for t in _TOOLS}
    _SEARCH = search
    server.instructions = (tool_search.INSTRUCTIONS if search else "") + _INSTRUCTIONS


_ANNOTATED_TOOLS = {t.name: t for t in schemas.TOOLS}

# Tools that read or change a definition: their answer says if the factory is connected to Git.
_DEFINITIONS = {n for n in _ANNOTATED_TOOLS if "definition" in n or n.startswith("create_") or n == "get_trigger"}


def _read_only(allow_writes_flag: bool = False, read_only_flag: bool = False) -> bool:
    """Read-only unless writes are allowed by flag or env; a read-only flag or env always wins."""
    if read_only_flag or _env_flag("ADF_MCP_READ_ONLY"):
        return True
    return not (allow_writes_flag or _env_flag("ADF_MCP_ALLOW_WRITES"))


_select_tools(_read_only(), _env_flag("ADF_MCP_TOOL_SEARCH"))


@server.list_tools()
async def list_tools() -> list[Tool]:
    # The tools' code imports the Azure SDK, which would be over a third of the start. The
    # client needs only the schemas to get going, so load the code behind this answer. A call
    # that comes sooner waits for the same import; if it fails, that call reports the error.
    if "lakeward_adf.tools" not in sys.modules:
        threading.Thread(target=importlib.import_module, args=("lakeward_adf.tools",), daemon=True).start()
    return tool_search.listed(_TOOLS) if _SEARCH else _TOOLS


def _log_call_best_effort(*args, **kwargs) -> None:
    """
    Audit logging must never affect the outcome the caller sees. If logging itself fails
    (disk error, a non-JSON-serializable value in `result`, etc.), that failure is swallowed
    here rather than propagating — otherwise a logging fault after a mutating call already
    succeeded would raise back to the caller, making the model believe the mutation failed and
    potentially retry an already-applied irreversible operation.
    """
    try:
        audit.log_call(*args, **kwargs)
    except Exception as log_exc:
        print(f"[lakeward_adf] audit logging failed (tool result unaffected): {log_exc}", file=sys.stderr)


def _caller() -> str | None:
    """Client address of the HTTP request behind this call; None over stdio."""
    try:
        request = server.request_context.request
    except LookupError:
        return None
    return getattr(getattr(request, "client", None), "host", None)


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> CallToolResult:
    if _SEARCH:
        if name == tool_search.FIND.name:
            found = tool_search.find(_TOOLS, arguments["query"])
            return CallToolResult(content=[TextContent(type="text", text=json.dumps(found))])
        # From here on it is the real tool's call: same write gate, same audit entry.
        name, arguments = tool_search.unwrap(name, arguments, _ANNOTATED_TOOLS)
    if name not in _ANNOTATED_TOOLS:
        raise ValueError(f"Unknown tool: {name}")
    if name not in _ANNOTATIONS:
        how = (
            "the server was started read-only (--read-only or ADF_MCP_READ_ONLY=1): the human "
            "must remove that setting and start it with --allow-writes"
            if _env_flag("ADF_MCP_READ_ONLY") or "--read-only" in sys.argv
            else "writes are off by default: the human must restart the server with --allow-writes "
            "(or ADF_MCP_ALLOW_WRITES=1)"
        )
        _log_call_best_effort(
            name,
            arguments,
            mutating=True,
            client=_caller(),
            duration_ms=0,
            result={"error": "writes_off"},
            blocked=True,
        )
        raise ValueError(f"{name} changes the factory, and write tools are off: {how}.")
    loop = asyncio.get_running_loop()
    mutating = not _ANNOTATIONS[name].readOnlyHint

    note = None  # a second text next to the result, so a definition stays usable as it is

    def invoke() -> dict:
        nonlocal note
        # Only the arguments a tool declares are accepted, so nothing else (credentials, or
        # parameters a tool doesn't expose) can ever reach the code behind it.
        allowed = _ANNOTATED_TOOLS[name].inputSchema.get("properties", {})
        if unknown := sorted(set(arguments) - set(allowed)):
            return {"error": f"Unknown argument(s) for {name}: {', '.join(unknown)}"}
        # Here, not at the top of the file: see list_tools.
        from lakeward_adf.tools import TOOL_REGISTRY
        from lakeward_adf.tools.factories import TargetError, git_note, resolve_target

        fn = TOOL_REGISTRY[name]
        if name == "list_factories":
            return fn(subscription_id=arguments.get("subscription_id"))
        try:
            target = resolve_target(arguments)
        except TargetError as exc:
            return {"error": str(exc)}
        result = fn(**{**arguments, **target})
        if name in _DEFINITIONS and "error" not in result:
            note = git_note(**target)
        return result

    caller = _caller()
    start = time.monotonic()
    try:
        result = await loop.run_in_executor(None, invoke)
    except Exception as exc:
        _log_call_best_effort(
            name, arguments, mutating=mutating, client=caller, duration_ms=(time.monotonic() - start) * 1000, error=exc
        )
        raise
    # Many tool functions signal a blocked write or a required human confirmation (e.g. the
    # pre-delete rollback gate) by returning an {"error": ...}/{"requires_confirmation": ...}
    # dict rather than raising — without this check those outcomes look identical to a real
    # success at the protocol level (isError=False), which a non-content-sniffing caller
    # (or the audit log) can't tell apart from an actual mutation having happened.
    # A tool's own error is text; an activity run's `error` (get_activity_run_io) is data.
    blocked = isinstance(result, dict) and isinstance(result.get("error"), str)
    requires_confirmation = isinstance(result, dict) and result.get("requires_confirmation") is True
    _log_call_best_effort(
        name,
        arguments,
        mutating=mutating,
        client=caller,
        duration_ms=(time.monotonic() - start) * 1000,
        result=result,
        blocked=blocked,
        requires_confirmation=requires_confirmation,
    )
    return CallToolResult(
        content=[TextContent(type="text", text=text) for text in (json.dumps(result), note) if text],
        isError=blocked or requires_confirmation,
    )


async def run():
    async with stdio_server() as streams:
        await server.run(*streams, server.create_initialization_options())


# Renamed settings. Fail closed rather than silently run as a different identity
# (DefaultAzureCredential would otherwise fall back to the user's own az login).
_RENAMED = {
    "ADF_TENANT_ID": "AZURE_TENANT_ID",
    "ADF_CLIENT_ID": "AZURE_CLIENT_ID",
    "ADF_CLIENT_SECRET": "AZURE_CLIENT_SECRET",
    "ADF_SUBSCRIPTION_ID": "AZURE_SUBSCRIPTION_ID",
}


def _check_renamed_settings() -> None:
    if old := [k for k in _RENAMED if os.environ.get(k)]:
        sys.exit("lakeward-adf: rename " + ", ".join(f"{k} -> {_RENAMED[k]}" for k in old))


def main() -> None:
    _check_renamed_settings()
    parser = argparse.ArgumentParser(prog="lakeward-adf", description="Azure Data Factory MCP server.")
    parser.add_argument(
        "--allow-writes", action="store_true", help="expose the tools that change the factory (off by default)"
    )
    parser.add_argument(
        "--read-only", action="store_true", help="expose only read-only tools (overrides --allow-writes)"
    )
    parser.add_argument(
        "--tool-search",
        action="store_true",
        help="list three search tools instead of every tool, for clients without tool search of their own",
    )
    parser.add_argument(
        "--transport",
        choices=["stdio", "http"],
        default="stdio",
        help="stdio (started by an MCP client, the default) or http (self-hosted)",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="HTTP address to listen on (default 127.0.0.1; others need --behind-tls-proxy)",
    )
    parser.add_argument("--port", type=int, default=8765, help="HTTP port (default 8765)")
    parser.add_argument(
        "--allowed-host",
        action="append",
        default=[],
        metavar="HOST[:PORT]",
        help="extra Host header to accept, e.g. the public name behind a proxy (repeatable)",
    )
    parser.add_argument(
        "--behind-tls-proxy",
        action="store_true",
        help="allow a non-local --host because a TLS-terminating proxy sits in front",
    )
    args = parser.parse_args()
    audit.restrict_state()
    _select_tools(_read_only(args.allow_writes, args.read_only), args.tool_search or _env_flag("ADF_MCP_TOOL_SEARCH"))
    if args.transport == "http":
        from lakeward_adf import http_transport

        http_transport.serve(server, audit.STATE_DIR, args.port, args.host, args.allowed_host, args.behind_tls_proxy)
    else:
        asyncio.run(run())


if __name__ == "__main__":
    main()
