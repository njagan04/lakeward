"""Every tool, called through the server and the real Azure SDK, against an in-memory factory."""

import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from azure.core.pipeline.policies import SansIOHTTPPolicy
from azure.mgmt.datafactory import DataFactoryManagementClient
from fake_azure import SUBSCRIPTION, TARGET, FakeAzure
from mcp.shared.memory import create_connected_server_and_client_session as connect

from lakeward_adf import audit, schemas, server
from lakeward_adf.tools import _checkpoints, _shared, factories

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import smoke  # noqa: E402

PIPELINE = {
    "activities": [
        {
            "name": "run child",
            "type": "ExecutePipeline",
            "typeProperties": {"pipeline": {"referenceName": "child", "type": "PipelineReference"}},
        },
        {"name": "wait", "type": "Wait", "typeProperties": {"waitTimeInSeconds": 1}},
    ]
}
TRIGGER = {
    "type": "ScheduleTrigger",
    "pipelines": [{"pipelineReference": {"referenceName": "load", "type": "PipelineReference"}}],
    "typeProperties": {
        "recurrence": {"frequency": "Day", "interval": 1, "startTime": "2026-01-01T00:00:00.000Z", "timeZone": "UTC"}
    },
}
LINKED_SERVICE = {
    "type": "HttpServer",
    "typeProperties": {"url": "https://example.com", "authenticationType": "Anonymous"},
}
DATASET = {
    "type": "Json",
    "linkedServiceName": {"referenceName": "web", "type": "LinkedServiceReference"},
    "typeProperties": {"location": {"type": "HttpServerLocation"}},
}
DATA_FLOW = {"type": "MappingDataFlow", "typeProperties": {"scriptLines": ["source() ~> a"]}}
ERROR = {"errorCode": "42", "message": "no such table", "failureType": "UserError", "target": "copy"}
START, END = "2026-12-26T10:00:00+00:00", "2026-12-26T10:05:00+00:00"
SHOWN_START, SHOWN_END = START.replace("T", " "), END.replace("T", " ")
RUN = {
    "run_id": "run-1",
    "status": "Failed",
    "start": SHOWN_START,
    "end": SHOWN_END,
    "triggered_by": {"name": "nightly", "type": "ScheduleTrigger"},
}
LEAF = {
    "pipeline_name": "load",
    "run_id": "run-1",
    "activity_name": "copy",
    "activity_type": "Copy",
    "activity_run_id": "act-1",
    "error_code": "42",
    "failure_type": "UserError",
    "error_source": "copy",
    "message": "no such table",
}

# tool -> (arguments, the result, or the part of it that matters)
READS = {
    "list_factories": (
        {},
        {
            "factories": [
                {"factory_name": "f1x", "resource_group": "rg", "subscription_id": SUBSCRIPTION, "location": "test"}
            ]
        },
    ),
    "list_pipelines": ({}, {"pipelines": ["load"]}),
    "list_datasets": ({}, {"datasets": [{"name": "sales", "type": "Json", "linked_service_name": "web"}]}),
    "list_data_flows": ({}, {"data_flows": [{"name": "clean", "type": "MappingDataFlow"}]}),
    "list_linked_services": ({}, {"linked_services": [{"name": "web", "type": "HttpServer"}]}),
    "list_triggers": ({}, {"triggers": [{"name": "nightly", "type": "ScheduleTrigger", "runtime_state": "Started"}]}),
    "list_global_parameters": ({}, {"global_parameters": [{"name": "env", "type": "String", "value": "dev"}]}),
    "get_pipeline_definition": (
        {"pipeline_name": "load"},
        {
            "name": "load",
            "activities": [
                {"name": "run child", "type": "ExecutePipeline", "references_pipeline": "child"},
                {"name": "wait", "type": "Wait"},
            ],
        },
    ),
    "get_pipeline_definition_raw": ({"pipeline_name": "load"}, PIPELINE),
    "get_dataset_definition_raw": ({"dataset_name": "sales"}, DATASET),
    "get_data_flow_definition": ({"data_flow_name": "clean"}, DATA_FLOW),
    "get_linked_service": ({"service_name": "web"}, {"name": "web", "type": "HttpServer"}),
    "get_linked_service_definition_raw": ({"service_name": "web"}, LINKED_SERVICE),
    "get_trigger": (
        {"trigger_name": "nightly"},
        {"name": "nightly", "type": "ScheduleTrigger", "runtime_state": "Started", "definition": TRIGGER},
    ),
    "get_global_parameter_definition_raw": ({"global_parameter_name": "env"}, {"type": "String", "value": "dev"}),
    "get_integration_runtime_status": (
        {"integration_runtime_name": "ssis"},
        {
            "name": "ssis",
            "type": "Managed",
            "state": "Stopped",
            "errors": [{"time": SHOWN_START, "code": "E1", "message": "no quota"}],
        },
    ),
    "list_integration_runtimes": (
        {},
        {
            "integration_runtimes": [
                {"name": "ssis", "type": "Azure-SSIS", "description": None},
                {"name": "onprem", "type": "SelfHosted", "description": "office"},
                {"name": "auto", "type": "Azure", "description": None},
            ]
        },
    ),
    "get_pipeline_run_status": (
        {"run_id": "run-1"},
        {
            "run_id": "run-1",
            "pipeline_name": "load",
            "status": "Failed",
            "message": "copy failed",
            "parameters": {"day": "2026-12-24"},
        },
    ),
    "get_pipeline_run_history": ({"pipeline_name": "load"}, {"runs": [RUN]}),
    "list_pipeline_runs": (
        {},
        {"runs": [{"pipeline_name": "load", **RUN}, {"pipeline_name": "other", **RUN, "run_id": "run-2"}]},
    ),
    "list_activity_runs": (
        {"run_id": "run-1"},
        {
            "run_id": "run-1",
            "activities": [
                {
                    "activity_run_id": "act-1",
                    "activity_name": "copy",
                    "activity_type": "Copy",
                    "status": "Failed",
                    "start": SHOWN_START,
                    "end": SHOWN_END,
                    "duration_in_ms": 300,
                }
            ],
        },
    ),
    "get_activity_run_io": (
        {"run_id": "run-1", "activity_run_id": "act-1"},
        {"input": {"query": "select 1"}, "output": {"rowsRead": 0}, "error": ERROR},
    ),
    "get_activity_run_error": (
        {"pipeline_name": "load", "event_timestamp": END},
        {"run_id": "run-1", "depth": 1, "leaf": LEAF},
    ),
    "get_activity_run_history": (
        {"pipeline_name": "load"},
        {
            "pipeline_name": "load",
            "runs_checked": 1,
            "failed_activity_summary": [
                {
                    "activity_name": "copy",
                    "failure_count": 1,
                    "last_failed_at": SHOWN_END,
                    "last_error_code": "42",
                    "last_failure_type": "UserError",
                    "last_error_source": "copy",
                    "last_activity_run_id": "act-1",
                }
            ],
        },
    ),
    "get_trigger_run_history": (
        {"trigger_name": "nightly"},
        {
            "runs": [
                {
                    "trigger_run_id": "t-1",
                    "trigger_name": "nightly",
                    "status": "Failed",
                    "message": "late",
                    "timestamp": SHOWN_START,
                }
            ]
        },
    ),
}

# tool -> (arguments, the part of the result that matters, the one request Azure must get)
RUNS = {
    "rerun_pipeline": (
        {"pipeline_name": "load", "parameters": {"day": "2026-12-26"}},
        {"new_run_id": "new-run"},
        ("pipelines/load/createRun", {"day": "2026-12-26"}),
    ),
    "cancel_pipeline_run": (
        {"run_id": "run-1"},
        {"cancelled": True},
        ("pipelineruns/run-1/cancel", {"isRecursive": "true"}),
    ),
    "start_trigger": ({"trigger_name": "nightly"}, {"runtime_state": "Started"}, ("triggers/nightly/start", None)),
    "stop_trigger": ({"trigger_name": "nightly"}, {"runtime_state": "Stopped"}, ("triggers/nightly/stop", None)),
    "rerun_trigger_run": (
        {"trigger_name": "nightly", "trigger_run_id": "t-1"},
        {"reran": True},
        ("triggers/nightly/triggerRuns/t-1/rerun", None),
    ),
    "cancel_trigger_run": (
        {"trigger_name": "nightly", "trigger_run_id": "t-1"},
        {"cancelled": True},
        ("triggers/nightly/triggerRuns/t-1/cancel", None),
    ),
    "start_integration_runtime": (
        {"integration_runtime_name": "ssis"},
        {"requested": "start", "state": "Starting"},
        ("integrationRuntimes/ssis/start", None),
    ),
    "stop_integration_runtime": (
        {"integration_runtime_name": "ssis"},
        {"requested": "stop", "state": "Stopping"},
        ("integrationRuntimes/ssis/stop", None),
    ),
}


class ToolsTest(unittest.IsolatedAsyncioTestCase):
    maxDiff = None

    def setUp(self):
        self.azure = FakeAzure()
        self.addCleanup(self.azure.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        factories._GIT_NOTES.clear()
        self.addCleanup(factories._GIT_NOTES.clear)
        factories._FOUND.clear()
        self.addCleanup(factories._FOUND.clear)
        _shared._client.cache_clear()
        self.addCleanup(_shared._client.cache_clear)
        self.addCleanup(server._select_tools, server._read_only())
        server._select_tools(read_only=False)

        factories._arm.cache_clear()
        self.addCleanup(factories._arm.cache_clear)

        def sdk(credential, subscription, **options):
            # The SDK's own login step refuses plain HTTP.
            return DataFactoryManagementClient(
                credential, subscription, base_url=self.azure.url, authentication_policy=SansIOHTTPPolicy(), **options
            )

        for patcher in (
            mock.patch.object(_checkpoints, "_SNAPSHOT_DIR", Path(tmp.name) / "snapshots"),
            mock.patch.object(audit, "_LOG_DIR", Path(tmp.name) / "logs"),
            mock.patch.object(_shared, "DataFactoryManagementClient", sdk),
            mock.patch.object(_shared, "get_credential"),
            mock.patch.object(factories, "default_subscription", return_value=SUBSCRIPTION),
            mock.patch.object(factories, "_ARM", self.azure.url),
            mock.patch.object(factories, "get_credential"),
            mock.patch.object(factories, "BearerTokenCredentialPolicy", lambda *_: SansIOHTTPPolicy()),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def fill(self):
        put = self.azure.put
        put("pipelines", "load", copy.deepcopy(PIPELINE))
        put("triggers", "nightly", {**copy.deepcopy(TRIGGER), "runtimeState": "Started"})
        put("linkedservices", "web", copy.deepcopy(LINKED_SERVICE))
        put("datasets", "sales", copy.deepcopy(DATASET))
        put("dataflows", "clean", copy.deepcopy(DATA_FLOW))
        put("globalParameters", "default", {"env": {"type": "String", "value": "dev"}})
        # The definition and the status in one: Azure keeps them apart, but the fields don't clash.
        problem = {"time": START, "code": "E1", "message": "no quota"}
        ssis = {"ssisProperties": {"edition": "Standard"}, "otherErrors": [problem]}
        put("integrationRuntimes", "ssis", {"type": "Managed", "state": "Stopped", "typeProperties": ssis})
        node = {"nodeName": "n1", "machineName": "vm1", "status": "Offline", "version": "5.1", "lastConnectTime": START}
        onprem = {"version": "5.1", "latestVersion": "5.9", "autoUpdate": "Off", "nodes": [node]}
        shared = {"type": "SelfHosted", "state": "Offline", "description": "office"}
        put("integrationRuntimes", "onprem", {**shared, "typeProperties": onprem})
        put("integrationRuntimes", "auto", {"type": "Managed", "state": "Online"})
        run = {
            "runId": "run-1",
            "pipelineName": "load",
            "status": "Failed",
            "message": "copy failed",
            "parameters": {"day": "2026-12-24"},
            "runStart": START,
            "runEnd": END,
            "invokedBy": {"name": "nightly", "invokedByType": "ScheduleTrigger"},
        }
        self.azure.pipeline_runs = [run, {**run, "runId": "run-2", "pipelineName": "other"}]
        self.azure.activity_runs["run-1"] = [
            {
                "activityRunId": "act-1",
                "activityName": "copy",
                "activityType": "Copy",
                "status": "Failed",
                "activityRunStart": START,
                "activityRunEnd": END,
                "durationInMs": 300,
                "input": {"query": "select 1"},
                "output": {"rowsRead": 0},
                "error": ERROR,
            }
        ]
        trigger_run = {
            "triggerRunId": "t-1",
            "triggerName": "nightly",
            "status": "Failed",
            "message": "late",
            "triggerRunTimestamp": START,
        }
        self.azure.trigger_runs = [trigger_run, {**trigger_run, "triggerRunId": "t-2", "triggerName": "other"}]

    async def call(self, session, tool, arguments):
        result = await session.call_tool(tool, arguments)
        self.assertFalse(result.isError, f"{tool}: {result.content[0].text}")
        return json.loads(result.content[0].text)

    def assertPart(self, expected, result):
        self.assertEqual(expected, {k: result.get(k) for k in expected})

    def test_every_tool_is_covered(self):
        cycles = {f"create_{k}" for k in smoke._kinds("x")} | {f"update_{k}_definition" for k in smoke._kinds("x")}
        history = {"list_snapshots", "back_definition", "forward_definition", "rollback_definition"}
        self.assertEqual({t.name for t in schemas.TOOLS}, {*READS, *RUNS} | cycles | history)

    async def test_reads(self):
        self.fill()
        before = copy.deepcopy(self.azure.resources)
        async with connect(server.server) as session:
            for tool, (arguments, expected) in READS.items():
                with self.subTest(tool):
                    target = {"subscription_id": SUBSCRIPTION} if tool == "list_factories" else TARGET
                    self.assertPart(expected, await self.call(session, tool, {**target, **arguments}))
        self.assertEqual((self.azure.resources, self.azure.actions), (before, []))  # reads change nothing

    async def test_actions(self):
        self.fill()
        async with connect(server.server) as session:
            for tool, (arguments, expected, request) in RUNS.items():
                with self.subTest(tool):
                    self.azure.actions.clear()
                    result = await self.call(session, tool, {**TARGET, **arguments, "reason": "why"})
                    self.assertPart({**expected, "reason": "why"}, result)
                    self.assertEqual(self.azure.actions, [request])

    async def test_run_lists_filter_by_status_and_say_when_they_are_cut(self):
        self.fill()
        for runs in (self.azure.pipeline_runs, self.azure.activity_runs["run-1"], self.azure.trigger_runs):
            ok = {**runs[0], "status": "Succeeded"}
            runs[1:] = [ok, ok]
        lists = (
            ("list_pipeline_runs", "runs", {}),
            ("get_pipeline_run_history", "runs", {"pipeline_name": "load"}),
            ("list_activity_runs", "activities", {"run_id": "run-1"}),
            ("get_trigger_run_history", "runs", {"trigger_name": "nightly"}),
        )
        async with connect(server.server) as session:
            for tool, key, arguments in lists:
                with self.subTest(tool):
                    for extra, count, cut in (
                        ({}, 3, False),
                        ({"status": "Failed"}, 1, False),
                        ({"limit": 2}, 2, True),
                        ({"limit": 2, "status": "Succeeded"}, 2, False),
                    ):
                        result = await self.call(session, tool, {**TARGET, **arguments, **extra})
                        self.assertEqual((len(result[key]), "more" in result), (count, cut), extra)
                    for bad in ({"status": "failed"}, {"limit": 0}, {"limit": 5000}):
                        self.assertTrue((await session.call_tool(tool, {**TARGET, **arguments, **bad})).isError, bad)

    async def test_diagnosis_looks_from_the_start_of_the_run(self):
        self.fill()
        self.azure.pipeline_runs[0]["runStart"] = "2026-12-26T06:00:00+00:00"  # failed hours before the run ended
        async with connect(server.server) as session:
            arguments = {**TARGET, "pipeline_name": "load", "event_timestamp": END}
            await self.call(session, "get_activity_run_error", arguments)
        self.assertTrue(self.azure.last_query["lastUpdatedAfter"].startswith("2026-12-26T06:00:00"))

    async def test_undo_after_an_undo_and_a_new_change(self):
        """back restores what the last change replaced, not the line above it in the history."""
        load = {"resource_type": "pipeline", "name": "load", "reason": "why"}
        async with connect(server.server) as session:

            async def save(tool, text, **extra):
                export = {"name": "load", "properties": {**PIPELINE, "description": text}}  # as ADF Studio exports it
                arguments = {**TARGET, "pipeline_name": "load", "definition": export, "reason": "why", **extra}
                await self.call(session, tool, arguments)

            async def moved(tool, expected):
                await self.call(session, tool, {**TARGET, **load})
                self.assertEqual(self.azure.resources["pipelines", "load"]["properties"]["description"], expected)

            await save("create_pipeline", "A")
            await save("update_pipeline_definition", "B", change_summary="b")
            await moved("back_definition", "A")
            await save("update_pipeline_definition", "C", change_summary="c")
            await moved("back_definition", "A")
            await moved("forward_definition", "C")
            # The same when the change after the undo was made in ADF Studio.
            await moved("back_definition", "A")
            self.azure.resources["pipelines", "load"]["properties"]["description"] = "studio"
            await moved("back_definition", "A")
            await moved("forward_definition", "studio")

    async def test_a_self_hosted_runtime_shows_its_machines(self):
        self.fill()
        async with connect(server.server) as session:
            arguments = {**TARGET, "integration_runtime_name": "onprem"}
            status = await self.call(session, "get_integration_runtime_status", arguments)
        self.assertPart({"state": "Offline", "version": "5.1", "latest_version": "5.9", "auto_update": "Off"}, status)
        self.assertPart({"name": "n1", "machine": "vm1", "status": "Offline"}, status["nodes"][0])
        self.assertEqual(status["nodes"][0]["last_connected"], SHOWN_START)

    async def test_a_factory_connected_to_git_is_pointed_out(self):
        self.fill()
        repo = {"accountName": "contoso", "repositoryName": "adf", "collaborationBranch": "main", "rootFolder": "/"}
        github = {"type": "FactoryGitHubConfiguration", **repo}
        devops = {"type": "FactoryVSTSConfiguration", "projectName": "data", **repo}
        read = ("get_pipeline_definition_raw", {**TARGET, "pipeline_name": "load"})
        why = {"reason": "why", "change_summary": "what"}
        write = ("update_pipeline_definition", {**TARGET, "pipeline_name": "load", "definition": PIPELINE, **why})
        async with connect(server.server) as session:
            for config, git in ((github, "contoso/adf (branch main)"), (devops, "contoso/data/adf (branch main)")):
                factories._GIT_NOTES.clear()
                self.azure.factory["properties"] = {"repoConfiguration": config}
                for tool, arguments in (read, write):
                    result, note = (await session.call_tool(tool, arguments)).content
                    json.loads(result.text)  # the result itself stays plain
                    self.assertIn(f"connected to Git: {git}", note.text)
                listed = await self.call(session, "list_factories", {"subscription_id": SUBSCRIPTION})
                self.assertEqual(listed["factories"][0]["git"], git)
            self.assertEqual(len((await session.call_tool("list_pipelines", TARGET)).content), 1)

            factories._GIT_NOTES.clear()
            with mock.patch.object(factories, "_client", side_effect=RuntimeError):  # never fails the call
                done = await session.call_tool(*write)
            self.assertFalse(done.isError)
            self.assertIn("Could not check", done.content[1].text)

    async def test_a_factory_already_listed_is_not_searched_again(self):
        self.fill()
        self.azure.factory["properties"] = {
            "repoConfiguration": {
                "type": "FactoryGitHubConfiguration",
                "accountName": "contoso",
                "repositoryName": "adf",
            }
        }
        read = {"factory_name": "f1x", "pipeline_name": "load"}
        async with connect(server.server) as session:
            await self.call(session, "list_factories", {})
            self.azure.requests.clear()
            result = await session.call_tool("get_pipeline_definition_raw", read)
        self.assertEqual([path.rsplit("/", 1)[-1] for _, path in self.azure.requests], ["load"])
        self.assertIn("connected to Git: contoso/adf", result.content[1].text)
        with self.assertRaises(factories.TargetError):  # known, but not in the subscription the call names
            factories.resolve_target({"factory_name": "f1x", "subscription_id": SUBSCRIPTION[:-1] + "2"})

    async def test_a_dropped_connection_is_tried_again(self):
        async with connect(server.server) as session:
            self.azure.drop = 1
            listed = await self.call(session, "list_factories", {})
        self.assertEqual([f["factory_name"] for f in listed["factories"]], ["f1x"])

    async def test_a_failed_run_is_repeated_with_its_own_parameters(self):
        self.fill()
        load = {**TARGET, "pipeline_name": "load", "reason": "why"}
        async with connect(server.server) as session:
            for resume in (False, True):
                self.azure.actions.clear()
                arguments = {"run_id": "run-1", "from_failed_activity": resume}
                result = await self.call(session, "rerun_pipeline", {**load, **arguments})
                self.assertPart({"new_run_id": "new-run", "parameters": {"day": "2026-12-24"}}, result)
                query = {
                    "referencePipelineRunId": "run-1",
                    "isRecovery": "true",
                    "startFromFailure": str(resume).lower(),
                }
                self.assertEqual(self.azure.actions, [("pipelines/load/createRun", query)])

            self.azure.actions.clear()
            for arguments, error in (
                ({"from_failed_activity": True}, "run_id_required"),
                ({"run_id": "run-1", "parameters": {"day": "x"}}, "parameters_with_run_id"),
                ({"run_id": "run-2"}, "run_of_another_pipeline"),
            ):
                result = await session.call_tool("rerun_pipeline", {**load, **arguments})
                self.assertEqual((result.isError, json.loads(result.content[0].text)["error"]), (True, error))
            self.assertEqual(self.azure.actions, [])

            self.azure.activity_runs["run-1"][0]["recoveryStatus"] = "Skipped"
            listed = await self.call(session, "list_activity_runs", {**TARGET, "run_id": "run-1"})
            self.assertTrue(listed["activities"][0]["reused_from_earlier_run"])

    async def test_every_resource_type_goes_through_its_history(self):
        """The smoke test's own cycle: create, update, back, forward, rollback, delete, with the
        live definition checked after each step."""
        for search in (False, True):
            with self.subTest(tool_search=search):
                self.fill()
                before = {k: v["properties"] for k, v in copy.deepcopy(self.azure.resources).items()}
                server._select_tools(read_only=False, search=search)
                server.server._tool_cache.clear()
                async with connect(server.server) as session:
                    run = smoke.Smoke(session)
                    run.run_with = {} if search else None
                    with contextlib.redirect_stdout(io.StringIO()) as printed:
                        await smoke.write_cycles(run, "f1x")
                self.assertEqual(run.failures, 0, printed.getvalue())
                # Everything it made is gone and nothing else changed, "env" included.
                self.assertEqual({k: v["properties"] for k, v in self.azure.resources.items()}, before)


if __name__ == "__main__":
    unittest.main()
