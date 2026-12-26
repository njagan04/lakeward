"""
Smoke test against a real Data Factory, run by hand before a release. Not part of CI.

    uv run python scripts/smoke.py                          # read-only, first factory found
    uv run python scripts/smoke.py --factory NAME           # read-only, that factory
    uv run python scripts/smoke.py --write-factory NAME     # also creates and deletes one of each resource type

Starts the real server and talks to it as a client would, with your Azure login. Add
`--env-file .env` after `uv run` to log in with AZURE_* variables from a file. Prints tool
names, timings and counts, never definitions. The write part only touches resources
it creates itself (lakeward_smoke_<random>), never runs or starts them, and removes them at the end.
"""

import argparse
import asyncio
import json
import os
import secrets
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

    async def send(self, tool: str, arguments: dict):
        """The raw tool call, through the search tools with --tool-search."""
        if self.run_with is None:
            return await self.session.call_tool(tool, arguments)
        if tool not in self.run_with:
            found = json.loads((await self.session.call_tool("find_tools", {"query": tool})).content[0].text)
            self.run_with |= {t["tool_name"]: t["run_with"] for t in found["tools"]}
        return await self.session.call_tool(self.run_with[tool], {"tool_name": tool, "arguments": arguments})

    async def call(self, tool: str, *, expect_error: str | None = None, show=None, **args) -> dict:
        """Calls a tool and prints one line. `expect_error` is the refusal the call must get."""
        start = time.perf_counter()
        result = await self.send(tool, {**self.target, **args})
        ms = (time.perf_counter() - start) * 1000
        text = result.content[0].text if result.content else ""
        try:
            body = json.loads(text)
        except ValueError:  # the tool raised: the text is the exception's
            body = {"error": text}
        refused = "requires_confirmation" if body.get("requires_confirmation") else body.get("error")
        ok = refused == expect_error
        detail = (show(body) if show and not refused else refused) or ""
        tool += f" ({args['resource_type']})" if "resource_type" in args else ""
        self.report(ok, f"{tool:38} {ms:7.0f} ms  {' '.join(str(detail).split())[:400]}")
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
    await s.call("list_integration_runtimes", show=count("integration_runtimes"))
    if names := pipelines.get("pipelines"):
        await s.call(
            "get_pipeline_definition_raw",
            pipeline_name=names[0],
            show=lambda b: f"{len(b.get('activities', []))} activities",
        )
    await s.call("list_pipeline_runs", hours=24 * 7, show=count("runs"))
    runs = (await s.call("list_pipeline_runs", hours=24 * 7, status="Failed", show=count("runs"))).get("runs", [])
    s.check(all(r["status"] == "Failed" for r in runs), "status=Failed lists only failed runs")
    failed = next((r for r in runs if r["end"] != "None"), None)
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
    if leaf := error.get("leaf"):
        ids = {"run_id": leaf["run_id"], "activity_run_id": leaf["activity_run_id"]}
        payload = await s.send("get_activity_run_io", {**s.target, **ids})
        s.check(not payload.isError, "the failed activity's input and output can be read")


# Per resource type: the argument naming it, the tool that reads it back, and a definition that
# holds `text`, so a read shows which state is live. Nothing here connects anywhere or runs.
def _kinds(linked_service: str) -> dict:
    wait = {"name": "wait", "type": "Wait", "typeProperties": {"waitTimeInSeconds": 1}}
    recurrence = {"frequency": "Day", "interval": 1, "startTime": "2030-01-01T00:00:00Z", "timeZone": "UTC"}
    http = {"url": "https://example.com", "authenticationType": "Anonymous"}
    empty_flow = {"sources": [], "sinks": [], "transformations": [], "scriptLines": []}
    reference = {"referenceName": linked_service, "type": "LinkedServiceReference"}
    location = {"location": {"type": "HttpServerLocation"}}
    return {
        "pipeline": (
            "pipeline_name",
            "get_pipeline_definition_raw",
            lambda text: {"description": text, "activities": [wait]},
        ),
        "trigger": (
            "trigger_name",
            "get_trigger",
            lambda text: {
                "type": "ScheduleTrigger",
                "description": text,
                "typeProperties": {"recurrence": recurrence},
            },
        ),
        "linked_service": (
            "service_name",
            "get_linked_service_definition_raw",
            lambda text: {"type": "HttpServer", "description": text, "typeProperties": http},
        ),
        "dataset": (
            "dataset_name",
            "get_dataset_definition_raw",
            lambda text: {
                "type": "Json",
                "description": text,
                "linkedServiceName": reference,
                "typeProperties": location,
            },
        ),
        "data_flow": (
            "data_flow_name",
            "get_data_flow_definition",
            lambda text: {"type": "MappingDataFlow", "description": text, "typeProperties": empty_flow},
        ),
        "global_parameter": (
            "global_parameter_name",
            "get_global_parameter_definition_raw",
            lambda text: {"type": "String", "value": text},
        ),
    }


async def write_cycle(s: Smoke, resource_type: str, name: str, while_it_exists=None) -> None:
    """Create, update, back, forward and roll back one resource, checking the live definition each time."""
    argument, getter, definition = _kinds(name)[resource_type]
    resource, history = {argument: name}, {"resource_type": resource_type, "name": name}
    reason = "Lakeward smoke test"

    async def live_is(state: str) -> None:
        body = await s.call(getter, **resource)
        s.check(f"smoke {state}" in json.dumps(body), f"{resource_type}: state '{state}' is live")

    async def undo(confirm: bool, **expect) -> dict:
        return await s.call(
            "rollback_definition",
            **history,
            reason=reason,
            state_name="before-creation",
            confirm_delete=confirm,
            **expect,
        )

    create = f"create_{resource_type}"
    first = definition("smoke one")
    created = await s.call(create, **resource, definition=first, reason=reason, state_name="one")
    if not created.get("created"):
        return s.check(False, f"{resource_type} not created, rest skipped; check the factory for {name}")
    try:
        await live_is("one")
        exists = f"{resource_type}_already_exists"
        await s.call(create, **resource, definition=first, reason=reason, expect_error=exists)
        await s.call(
            f"update_{resource_type}_definition",
            **resource,
            definition=definition("smoke two"),
            reason=reason,
            change_summary="second state",
            state_name="two",
        )
        await live_is("two")
        await s.call("back_definition", **history, reason=reason)
        await live_is("one")
        await s.call("forward_definition", **history, reason=reason)
        await live_is("two")
        await s.call("rollback_definition", **history, reason=reason, state_name="one")
        await live_is("one")
        states = await s.call("list_snapshots", **history)
        names = [e["state_name"] for e in states.get("states", [])]
        s.check(names == ["before-creation", "one", "two"], f"{resource_type} history: {names}")
        await undo(False, expect_error="requires_confirmation")
        if while_it_exists:
            await while_it_exists
    finally:
        if (await undo(True)).get("deleted") is not True:
            print(f"\nDELETE BY HAND: {resource_type} {name} in factory {s.target['factory_name']}")
    left = await s.call(f"list_{resource_type}s")
    s.check(f"{resource_type}s" in left and name not in json.dumps(left), f"{resource_type}: the test one is gone")


async def write_cycles(s: Smoke, factory: str) -> None:
    """One cycle per resource type, at the same time: they don't depend on each other, except
    that the dataset needs the linked service."""
    s.target = {"factory_name": factory}
    name = f"lakeward_smoke_{secrets.token_hex(4)}"
    print(f"      writing to factory: {factory}, every resource is named {name}")
    miscased = {"activities": [{"name": "w", "type": "Wait", "typeProperties": {"wait_time_in_seconds": 1}}]}
    await s.call(
        "create_pipeline",
        pipeline_name=name,
        definition=miscased,
        reason="Lakeward smoke test",
        expect_error="possible_dropped_nested_fields",
    )
    results = await asyncio.gather(
        write_cycle(s, "linked_service", name, while_it_exists=write_cycle(s, "dataset", name)),
        *(write_cycle(s, kind, name) for kind in ("pipeline", "trigger", "data_flow", "global_parameter")),
        return_exceptions=True,  # one failing must not cut off another's clean-up
    )
    for error in results:
        if error:
            s.check(False, f"write cycle stopped: {error!r}")


async def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke test against a real Data Factory.")
    parser.add_argument("--factory", help="factory for the read-only part (default: ADF_FACTORY_NAME, else the first)")
    parser.add_argument("--write-factory", help="scratch factory to create and delete test resources in")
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
                await write_cycles(smoke, args.write_factory)
    print(f"\n{'FAILED: ' + str(smoke.failures) + ' checks' if smoke.failures else 'All checks passed'}")
    return 1 if smoke.failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
