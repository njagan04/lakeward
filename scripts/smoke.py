"""
Smoke test against a real Data Factory, run by hand before a release. Not part of CI.

    uv run python scripts/smoke.py                          # read-only, first factory found
    uv run python scripts/smoke.py --factory NAME           # read-only, that factory
    uv run python scripts/smoke.py --write-factory NAME     # also creates and deletes one pipeline

Starts the real server and talks to it as a client would, with your Azure login. Add
`--env-file .env` after `uv run` to log in with AZURE_* variables from a file. Prints tool
names, timings and counts, never definitions. The write part only touches a pipeline it
creates itself (lakeward_smoke_<time>), never runs it, and removes it at the end.
"""

import argparse
import asyncio
import json
import os
import sys
import tempfile
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SERVER = ["-W", "ignore", "-m", "mcp_adf.server"]


class Smoke:
    def __init__(self, session: ClientSession):
        self.session, self.target, self.failures = session, {}, 0
        self.run_with: dict[str, str] | None = None  # tool -> its runner, with --tool-search

    async def call(self, tool: str, *, expect_error: str | None = None, show=None, **args) -> dict:
        """Calls a tool and prints one line. `expect_error` is the refusal the call must get."""
        start = time.perf_counter()
        name, arguments = tool, {**self.target, **args}
        if self.run_with is not None:
            if tool not in self.run_with:
                found = json.loads((await self.session.call_tool("find_tools", {"query": tool})).content[0].text)
                self.run_with |= {t["tool_name"]: t["run_with"] for t in found["tools"]}
            name, arguments = self.run_with[tool], {"tool_name": tool, "arguments": arguments}
        result = await self.session.call_tool(name, arguments)
        ms = (time.perf_counter() - start) * 1000
        text = result.content[0].text if result.content else ""
        try:
            body = json.loads(text)
        except ValueError:  # the tool raised: the text is the exception's
            body = {"error": text}
        refused = "requires_confirmation" if body.get("requires_confirmation") else body.get("error")
        ok = refused == expect_error
        detail = (show(body) if show and not refused else refused) or ""
        self.report(ok, f"{tool:32} {ms:7.0f} ms  {' '.join(str(detail).split())[:400]}")
        return body

    def report(self, ok: bool, line: str) -> None:
        self.failures += not ok
        print(f"{'ok  ' if ok else 'FAIL'}  {line}", flush=True)

    def check(self, ok: bool, what: str) -> None:
        self.report(ok, what)


async def read_only(s: Smoke, factory: str | None) -> None:
    found = await s.call(
        "list_factories",
        show=lambda b: (
            f"{len(b['factories'])} factories, {len(b.get('skipped_subscriptions', []))} skipped subscriptions"
        ),
    )
    if "factories" not in found:
        return print("      can't log in or list subscriptions, so nothing else was tested")
    default = os.environ.get("ADF_FACTORY_NAME")
    if not factory and default:  # the server finds it itself, with ADF_RESOURCE_GROUP if that is set
        factory = default
    else:
        factory = factory or next((f["factory_name"] for f in found["factories"]), None)
        if not factory:
            return s.check(False, "no factory to test with")
        s.target = {"factory_name": factory}
    print(f"      factory: {factory}")

    def count(key):
        return lambda body: f"{len(body[key])} {key}"

    pipelines = await s.call("list_pipelines", show=count("pipelines"))
    await s.call("list_datasets", show=count("datasets"))
    await s.call("list_data_flows", show=count("data_flows"))
    await s.call("list_linked_services", show=count("linked_services"))
    await s.call("list_triggers", show=count("triggers"))
    await s.call("list_global_parameters", show=count("global_parameters"))
    if names := pipelines.get("pipelines"):
        await s.call(
            "get_pipeline_definition_raw",
            pipeline_name=names[0],
            show=lambda b: f"{len(b.get('activities', []))} activities",
        )
    runs = (await s.call("list_pipeline_runs", hours=24 * 7, show=count("runs"))).get("runs", [])
    failed = next((r for r in runs if r["status"] == "Failed" and r["end"] != "None"), None)
    if not failed:
        print("      no failed run in the last 7 days: failure diagnosis not tested")
        return
    name = failed["pipeline_name"]
    await s.call("get_activity_run_history", pipeline_name=name, days=7)
    error = await s.call(
        "get_activity_run_error",
        pipeline_name=name,
        event_timestamp=failed["end"],
        show=lambda b: f"{len(b.get('failed_branches', []))} failed branches",
    )
    s.check(error.get("run_id") == failed["run_id"], "the diagnosed run is the one that failed at that time")


async def write_cycle(s: Smoke, factory: str) -> None:
    """Create, update, back, forward and roll back one pipeline, checking the live definition each time."""
    s.target = {"factory_name": factory}
    pipeline = {"pipeline_name": f"lakeward_smoke_{int(time.time())}"}
    history = {"resource_type": "pipeline", "name": pipeline["pipeline_name"]}
    reason = "Lakeward smoke test"
    print(f"      writing to factory: {factory}, pipeline: {pipeline['pipeline_name']}")

    def definition(seconds: int, key: str = "waitTimeInSeconds") -> dict:
        return {"activities": [{"name": "wait", "type": "Wait", "typeProperties": {key: seconds}}]}

    async def live_is(seconds: int) -> None:
        body = await s.call("get_pipeline_definition_raw", **pipeline)
        activity = (body.get("activities") or [{}])[0]
        found = activity.get("typeProperties", {}).get("waitTimeInSeconds")
        s.check(found == seconds, f"the live pipeline waits {seconds} s (found {found})")

    async def undo(confirm: bool, **expect) -> dict:
        return await s.call(
            "rollback_definition",
            **history,
            reason=reason,
            state_name="before-creation",
            confirm_delete=confirm,
            **expect,
        )

    wrong = definition(1, key="wait_time_in_seconds")
    await s.call(
        "create_pipeline", **pipeline, definition=wrong, reason=reason, expect_error="possible_dropped_nested_fields"
    )
    created = await s.call("create_pipeline", **pipeline, definition=definition(1), reason=reason, state_name="one")
    if not created.get("created"):
        return s.check(False, f"not created, rest skipped; check the factory for {pipeline['pipeline_name']}")
    deleted = False
    try:
        await live_is(1)
        await s.call(
            "create_pipeline",
            **pipeline,
            definition=definition(9),
            reason=reason,
            expect_error="pipeline_already_exists",
        )
        await s.call(
            "update_pipeline_definition",
            **pipeline,
            definition=definition(2),
            reason=reason,
            change_summary="wait 2 s",
            state_name="two",
        )
        await live_is(2)
        await s.call("back_definition", **history, reason=reason)
        await live_is(1)
        await s.call("forward_definition", **history, reason=reason)
        await live_is(2)
        await s.call("rollback_definition", **history, reason=reason, state_name="one")
        await live_is(1)
        states = await s.call("list_snapshots", **history)
        names = [e["state_name"] for e in states.get("states", [])]
        s.check(names == ["before-creation", "one", "two"], f"history: {names}")
        await undo(False, expect_error="requires_confirmation")
    finally:
        deleted = (await undo(True)).get("deleted") is True
        if not deleted:
            print(f"\nDELETE BY HAND: pipeline {pipeline['pipeline_name']} in factory {factory}")
    left = await s.call("list_pipelines", show=lambda b: f"{len(b['pipelines'])} pipelines")
    s.check(pipeline["pipeline_name"] not in left.get("pipelines", [""]), "the test pipeline is gone")


async def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke test against a real Data Factory.")
    parser.add_argument("--factory", help="factory for the read-only part (default: ADF_FACTORY_NAME, else the first)")
    parser.add_argument("--write-factory", help="scratch factory to create and delete a test pipeline in")
    parser.add_argument("--tool-search", action="store_true", help="run every call through the search tools")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as home:  # never the user's own history and audit log
        env = {**os.environ, "ADF_MCP_HOME": home, "ADF_MCP_ALLOW_WRITES": "1" if args.write_factory else ""}
        server = StdioServerParameters(
            command=sys.executable, args=SERVER + ["--tool-search"] * args.tool_search, env=env
        )
        start = time.perf_counter()
        async with stdio_client(server) as streams, ClientSession(*streams) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            print(f"      server ready in {(time.perf_counter() - start) * 1000:.0f} ms, {len(tools)} tools")
            smoke = Smoke(session)
            if args.tool_search:
                smoke.run_with = {}
            await read_only(smoke, args.factory or args.write_factory)
            if args.write_factory and not smoke.failures:  # don't write when reading already fails
                await write_cycle(smoke, args.write_factory)
    print(f"\n{'FAILED: ' + str(smoke.failures) + ' checks' if smoke.failures else 'All checks passed'}")
    return 1 if smoke.failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
