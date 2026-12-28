"""--tool-search: three tools instead of all, the right one is found, and no gate is bypassed."""

import asyncio
import json
import unittest
from unittest import mock

from mcp.types import CallToolRequest, CallToolRequestParams

from lakeward_adf import schemas
from lakeward_adf.server import app as server
from lakeward_core import tool_search

TARGET = {"factory_name": "f1x", "resource_group": "rg", "subscription_id": "00000000-0000-0000-0000-000000000001"}
QUESTIONS = {
    "why did my nightly load fail": "get_activity_run_error",
    "which activities keep failing in this pipeline": "get_activity_run_history",
    "what ran in the factory in the last 24 hours": "list_pipeline_runs",
    "show me the full json of a pipeline": "get_pipeline_definition_raw",
    "change the timeout of a copy activity": "update_pipeline_definition",
    "undo my last pipeline change": "back_definition",
    "redo the change I just undid on the dataset": "forward_definition",
    "stop a job that is stuck": "cancel_pipeline_run",
    "run the pipeline again": "rerun_pipeline",
    "pause the schedule": "stop_trigger",
    "turn the trigger back on": "start_trigger",
    "which factories can I access": "list_factories",
    "is the self-hosted integration runtime online": "get_integration_runtime_status",
    "which integration runtimes are there": "list_integration_runtimes",
    "shut down the ssis runtime to save money": "stop_integration_runtime",
    "restore the linked service to a named version": "rollback_definition",
    "make a new dataset": "create_dataset",
    "list saved versions of a data flow": "list_snapshots",
    "change a global parameter value": "update_global_parameter_definition",
    "what connection does this linked service use": "get_linked_service",
    "see input and output of an activity": "get_activity_run_io",
    "list the triggers": "list_triggers",
}


class FindTest(unittest.TestCase):
    def names(self, query, tools=schemas.TOOLS):
        return [t["tool_name"] for t in tool_search.find(tools, query, server.synonyms)["tools"]]

    def test_everyday_questions_find_their_tool(self):
        for question, tool in QUESTIONS.items():
            with self.subTest(question):
                self.assertIn(tool, self.names(question))

    def test_a_tool_is_found_first_by_its_name(self):
        for tool in schemas.TOOLS:
            with self.subTest(tool.name):
                self.assertEqual(self.names(tool.name)[0], tool.name)

    def test_no_match_lists_the_names(self):
        self.assertEqual(len(tool_search.find(schemas.TOOLS, "zzz", {})["names"]), len(schemas.TOOLS))


class SearchModeTest(unittest.TestCase):
    def setUp(self):
        self.start(read_only=False)
        self.addCleanup(server.select_tools, server.read_only())

    def start(self, read_only):
        server.select_tools(read_only, search=True)
        asyncio.run(server.list_tools())
        server.server._tool_cache.clear()

    def call(self, name, arguments, fake=None):
        """Through the protocol's handler, so the SDK's own checks run too."""
        from lakeward_adf.tools import TOOL_REGISTRY

        request = CallToolRequest(method="tools/call", params=CallToolRequestParams(name=name, arguments=arguments))
        with (
            mock.patch.dict(TOOL_REGISTRY, fake or {}),
            mock.patch("lakeward_core.audit.log_call") as self.log,
        ):
            result = asyncio.run(server.server.request_handlers[CallToolRequest](request)).root
        return result.isError, result.content[0].text

    def test_lists_three_tools_and_two_when_read_only(self):
        self.assertEqual(
            [t.name for t in asyncio.run(server.list_tools())], ["find_tools", "run_read_tool", "run_write_tool"]
        )
        self.assertTrue(server.server.instructions.startswith("TOOLS ARE SEARCHED"))
        self.start(read_only=True)
        self.assertEqual([t.name for t in asyncio.run(server.list_tools())], ["find_tools", "run_read_tool"])

    def test_off_lists_every_tool(self):
        server.select_tools(read_only=False)
        self.assertEqual(asyncio.run(server.list_tools()), schemas.TOOLS)
        self.assertEqual(server.server.instructions, server.instructions)

    def test_runs_the_tool_and_logs_it_by_its_own_name(self):
        fake = {"list_pipelines": lambda **kw: {"pipelines": [kw["factory_name"]]}}
        error, text = self.call("run_read_tool", {"tool_name": "list_pipelines", "arguments": TARGET}, fake)
        self.assertEqual((error, json.loads(text)), (False, {"pipelines": ["f1x"]}))
        self.assertEqual(self.log.call_args.args, ("list_pipelines", TARGET))

    def test_a_write_cannot_pass_as_a_read(self):
        ran = []
        fake = {"rerun_pipeline": lambda **kw: ran.append(kw) or {}}
        arguments = {**TARGET, "pipeline_name": "p", "reason": "r"}
        for runner in ("run_read_tool", "rerun_pipeline"):
            wrapped = {"tool_name": "rerun_pipeline", "arguments": arguments}
            error, text = self.call(runner, wrapped if runner == "run_read_tool" else arguments, fake)
            self.assertTrue(error)
            self.assertIn("run_write_tool", text)
        self.assertEqual(ran, [])
        self.assertFalse(self.call("run_write_tool", wrapped, fake)[0])
        self.assertEqual(len(ran), 1)

    def test_read_only_server_neither_finds_nor_runs_writes(self):
        self.start(read_only=True)
        _, text = self.call("find_tools", {"query": "rerun_pipeline"})
        self.assertNotIn("run_write_tool", text)
        arguments = {**TARGET, "pipeline_name": "p", "reason": "r"}
        error, text = self.call("run_write_tool", {"tool_name": "rerun_pipeline", "arguments": arguments})
        self.assertTrue(error)
        self.assertIn("write tools are off", text)

    def test_the_real_tools_arguments_are_checked(self):
        for arguments, message in (
            ({**TARGET, "pipeline_name": "p"}, "'reason' is a required property"),
            ({**TARGET, "pipeline_name": "p", "reason": "r", "client_secret": "x"}, "Unknown argument"),
        ):
            error, text = self.call("run_write_tool", {"tool_name": "rerun_pipeline", "arguments": arguments})
            self.assertTrue(error)
            self.assertIn(message, text)
        self.assertIn("Unknown tool", self.call("run_read_tool", {"tool_name": "nope", "arguments": {}})[1])


if __name__ == "__main__":
    unittest.main()
