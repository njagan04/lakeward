"""The server every platform package starts: PlatformServer, told what is different about it."""

import argparse
import asyncio
import importlib
import json
import sys
import threading
import time
from collections.abc import Callable

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import CallToolResult, TextContent, Tool

from lakeward_core import audit, state, tool_search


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
        print(f"lakeward-{state.NAME}: audit logging failed (tool result unaffected): {log_exc}", file=sys.stderr)


def _caller(server: Server) -> str | None:
    """Client address of the HTTP request behind this call; None over stdio."""
    try:
        request = server.request_context.request
    except LookupError:
        return None
    return getattr(getattr(request, "client", None), "host", None)


class PlatformServer:
    """
    What every platform's server does the same way: which tools a client sees, the write gate,
    the check of the arguments, the audit entry, and starting over stdio or HTTP.

    `invoke(tool, arguments)` runs a tool, in a worker thread, and returns its result and an
    optional note: a second text next to the result, so a definition stays usable as it is.
    `code` is the module behind it, loaded after the client has its tool list.
    """

    def __init__(
        self,
        *,
        title: str,  # "Azure Data Factory"
        target: str,  # "factory": what the tools read and change
        tools: list[Tool],
        instructions: str,
        code: str,
        invoke: Callable[[str, dict], tuple[dict, str | None]],
        search_examples: str,
        synonyms: dict[str, str],
    ):
        self.title, self.target, self.tools, self.instructions = title, target, tools, instructions
        self.code, self.invoke, self.search_examples, self.synonyms = code, invoke, search_examples, synonyms
        self._by_name = {t.name: t for t in tools}
        self.server = Server(state.NAME, instructions=instructions)
        self.server.list_tools()(self.list_tools)
        self.server.call_tool()(self.call_tool)
        self.select_tools(self.read_only(), state.flag("TOOL_SEARCH"))

    def select_tools(self, read_only: bool, search: bool = False) -> None:
        """
        Read-only is the default: write tools are hidden and rejected unless the server is
        started with --allow-writes or <NAME>_MCP_ALLOW_WRITES=1. --read-only / <NAME>_MCP_READ_ONLY=1
        always wins, so a read-only deployment can't be opened up by one extra variable.
        With `search`, clients see the search tools instead of these (see tool_search).
        """
        self.offered = [t for t in self.tools if t.annotations.readOnlyHint or not read_only]
        self._annotations = {t.name: t.annotations for t in self.offered}
        self._search = search
        self.server.instructions = (tool_search.INSTRUCTIONS if search else "") + self.instructions

    @staticmethod
    def read_only(allow_writes_flag: bool = False, read_only_flag: bool = False) -> bool:
        """Read-only unless writes are allowed by flag or env; a read-only flag or env always wins."""
        if read_only_flag or state.flag("READ_ONLY"):
            return True
        return not (allow_writes_flag or state.flag("ALLOW_WRITES"))

    async def list_tools(self) -> list[Tool]:
        # The tools' code imports the platform's SDK, for Azure over a third of the start. The
        # client needs only the schemas to get going, so load the code behind this answer. A call
        # that comes sooner waits for the same import; if it fails, that call reports the error.
        if self.code not in sys.modules:
            threading.Thread(target=importlib.import_module, args=(self.code,), daemon=True).start()
        return (
            tool_search.listed(self.offered, self.title, self.target, self.search_examples)
            if self._search
            else self.offered
        )

    async def call_tool(self, name: str, arguments: dict) -> CallToolResult:
        if self._search:
            if name == tool_search.FIND:
                found = tool_search.find(self.offered, arguments["query"], self.synonyms)
                return CallToolResult(content=[TextContent(type="text", text=json.dumps(found))])
            # From here on it is the real tool's call: same write gate, same audit entry.
            name, arguments = tool_search.unwrap(name, arguments, self._by_name)
        if name not in self._by_name:
            raise ValueError(f"Unknown tool: {name}")
        if name not in self._annotations:
            how = (
                f"the server was started read-only (--read-only or {state.variable('READ_ONLY')}=1): the human "
                "must remove that setting and start it with --allow-writes"
                if state.flag("READ_ONLY") or "--read-only" in sys.argv
                else "writes are off by default: the human must restart the server with --allow-writes "
                f"(or {state.variable('ALLOW_WRITES')}=1)"
            )
            _log_call_best_effort(
                name,
                arguments,
                mutating=True,
                client=_caller(self.server),
                duration_ms=0,
                result={"error": "writes_off"},
                blocked=True,
            )
            raise ValueError(f"{name} changes the {self.target}, and write tools are off: {how}.")
        loop = asyncio.get_running_loop()
        mutating = not self._annotations[name].readOnlyHint

        def invoke() -> tuple[dict, str | None]:
            # Only the arguments a tool declares are accepted, so nothing else (credentials, or
            # parameters a tool doesn't expose) can ever reach the code behind it.
            allowed = self._by_name[name].inputSchema.get("properties", {})
            if unknown := sorted(set(arguments) - set(allowed)):
                return {"error": f"Unknown argument(s) for {name}: {', '.join(unknown)}"}, None
            return self.invoke(name, arguments)

        caller = _caller(self.server)
        start = time.monotonic()
        try:
            result, note = await loop.run_in_executor(None, invoke)
        except Exception as exc:
            _log_call_best_effort(
                name,
                arguments,
                mutating=mutating,
                client=caller,
                duration_ms=(time.monotonic() - start) * 1000,
                error=exc,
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

    async def run(self):
        async with stdio_server() as streams:
            await self.server.run(*streams, self.server.create_initialization_options())

    def main(self) -> None:
        parser = argparse.ArgumentParser(prog=f"lakeward-{state.NAME}", description=f"{self.title} MCP server.")
        parser.add_argument(
            "--allow-writes",
            action="store_true",
            help=f"expose the tools that change the {self.target} (off by default)",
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
        state.restrict()
        self.select_tools(
            self.read_only(args.allow_writes, args.read_only), args.tool_search or state.flag("TOOL_SEARCH")
        )
        if args.transport == "http":
            from lakeward_core import http_transport

            http_transport.serve(self.server, state.DIR, args.port, args.host, args.allowed_host, args.behind_tls_proxy)
        else:
            asyncio.run(self.run())
