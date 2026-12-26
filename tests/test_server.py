import asyncio
import importlib
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import mkdtemp
from unittest import mock

# Open by default: no target or credential configuration at all.
for _k in (
    "ADF_FACTORY_NAME",
    "ADF_RESOURCE_GROUP",
    "AZURE_SUBSCRIPTION_ID",
    "ADF_MCP_READ_ONLY",
    "ADF_MCP_ALLOW_WRITES",
):
    os.environ.pop(_k, None)
os.environ["ADF_MCP_HOME"] = mkdtemp()
_SUB = "00000000-0000-0000-0000-000000000001"

# ADF_MCP_HOME above is too late when another test module imported mcp_adf first (the
# state folder is fixed at import), so point the log and snapshot folders at a temporary
# folder for this module: tests never write into the real ~/.lakeward.
_patches = []


def setUpModule():
    from mcp_adf import audit
    from mcp_adf.tools import _checkpoints

    state = Path(os.environ["ADF_MCP_HOME"])
    _patches.extend(
        [
            mock.patch.object(audit, "_LOG_DIR", state / "_logs"),
            mock.patch.object(_checkpoints, "_SNAPSHOT_DIR", state / "_snapshot"),
        ]
    )
    for p in _patches:
        p.start()


def tearDownModule():
    for p in _patches:
        p.stop()


def _load_server(read_only: bool = False, allow_writes: bool = True):
    os.environ["ADF_MCP_READ_ONLY"] = "1" if read_only else ""
    os.environ["ADF_MCP_ALLOW_WRITES"] = "1" if allow_writes else ""
    sys.modules.pop("mcp_adf.server", None)
    return importlib.import_module("mcp_adf.server")


def _call(server, name, args, fake):
    from mcp_adf.tools import TOOL_REGISTRY

    with mock.patch.dict(TOOL_REGISTRY, {name: fake}):
        return asyncio.run(server.call_tool(name, args))


class ServerTest(unittest.TestCase):
    def test_every_schema_has_an_implementation(self):
        from mcp_adf import schemas, tools

        self.assertEqual({t.name for t in schemas.TOOLS}, set(tools.TOOL_REGISTRY))
        self.assertIn("list_factories", tools.TOOL_REGISTRY)

    def test_azure_is_imported_after_the_start_not_during_it(self):
        # A new process, because this one has the Azure SDK loaded already.
        code = (
            "import asyncio, sys, threading; from mcp_adf import server\n"
            "print(sorted(m for m in sys.modules if m.startswith(('azure', 'msal', 'mcp_adf.tools'))))\n"
            "asyncio.run(server.list_tools())\n"
            "[t.join() for t in threading.enumerate() if t is not threading.main_thread()]\n"
            "print('mcp_adf.tools' in sys.modules and 'azure.identity' in sys.modules)"
        )
        root = Path(__file__).resolve().parent.parent
        run = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True, check=True)
        self.assertEqual(run.stdout.split("\n")[:2], ["[]", "True"])

    def test_starts_with_no_configuration(self):
        self.assertEqual(len(_load_server()._TOOLS), 49)

    def test_read_only_by_default(self):
        tools = _load_server(allow_writes=False)._TOOLS
        self.assertTrue(tools and all(t.annotations.readOnlyHint for t in tools))

    def test_read_only_wins_over_allow_writes(self):
        tools = _load_server(read_only=True, allow_writes=True)._TOOLS
        self.assertTrue(all(t.annotations.readOnlyHint for t in tools))

    def test_read_only_env_wins_over_allow_writes_flag(self):
        server = _load_server(read_only=True, allow_writes=False)
        with (
            mock.patch.object(sys, "argv", ["lakeward-adf", "--allow-writes"]),
            mock.patch.object(server, "run", lambda: None),
            mock.patch.object(server.asyncio, "run"),
        ):
            server.main()
        self.assertTrue(all(t.annotations.readOnlyHint for t in server._TOOLS))

    def test_allow_writes_flag_opens_writes(self):
        server = _load_server(allow_writes=False)
        with (
            mock.patch.object(sys, "argv", ["lakeward-adf", "--allow-writes"]),
            mock.patch.object(server, "run", lambda: None),
            mock.patch.object(server.asyncio, "run"),
        ):
            server.main()
        self.assertEqual(len(server._TOOLS), 49)

    def test_write_tool_blocked_by_read_only_says_to_remove_it(self):
        server = _load_server(read_only=True)
        with self.assertRaisesRegex(ValueError, "remove that setting"):
            asyncio.run(server.call_tool("rerun_pipeline", {"factory_name": "f1"}))

    def test_write_tool_when_writes_are_off_says_how_to_enable(self):
        server = _load_server(allow_writes=False)
        with (
            mock.patch.object(server.audit, "log_call") as log,
            self.assertRaisesRegex(ValueError, "--allow-writes"),
        ):
            asyncio.run(server.call_tool("rerun_pipeline", {"factory_name": "f1"}))
        self.assertEqual((log.call_args.args[0], log.call_args.kwargs["blocked"]), ("rerun_pipeline", True))

    def test_every_resource_tool_accepts_a_target(self):
        from mcp_adf import schemas

        for t in schemas.TOOLS:
            if t.name != "list_factories":
                self.assertIn("factory_name", t.inputSchema["properties"], t.name)

    def test_instructions_are_shipped(self):
        text = _load_server()._INSTRUCTIONS
        self.assertIn("DIAGNOSE FULLY", text)
        self.assertIn("list_factories", text)

    def test_read_only_hides_mutating_tools(self):
        full, ro = _load_server()._TOOLS, _load_server(read_only=True)._TOOLS
        self.assertTrue(all(t.annotations.readOnlyHint for t in ro))
        self.assertLess(len(ro), len(full))

    def test_missing_factory_is_a_tool_error_not_a_crash(self):
        result = _call(_load_server(), "list_pipelines", {}, lambda **kw: {})
        self.assertTrue(result.isError)
        self.assertIn("list_factories", result.content[0].text)

    def test_target_from_arguments(self):
        seen = {}
        args = {"factory_name": "f1x", "resource_group": "rg1", "subscription_id": _SUB}
        _call(_load_server(), "list_pipelines", args, lambda **kw: seen.update(kw) or {})
        self.assertEqual((seen["factory_name"], seen["resource_group"], seen["subscription_id"]), ("f1x", "rg1", _SUB))

    def test_credentials_and_unknown_arguments_are_rejected(self):
        called = []
        args = {"factory_name": "f1x", "resource_group": "rg1", "subscription_id": _SUB, "tenant_id": "evil"}
        result = _call(_load_server(), "list_pipelines", args, lambda **kw: called.append(kw) or {})
        self.assertTrue(result.isError)
        self.assertIn("tenant_id", result.content[0].text)
        self.assertEqual(called, [])

    def test_resource_group_is_looked_up_from_the_factory(self):
        from mcp_adf.tools import factories

        factories._FOUND.clear()
        fake = [{"factory_name": "F1X", "resource_group": "rg-found", "subscription_id": _SUB, "location": "x"}]
        with (
            mock.patch.object(factories, "_factories_in", return_value=fake),
            mock.patch.object(factories, "_subscriptions", return_value=[_SUB]),
            mock.patch.object(factories, "default_subscription", return_value=None),
        ):
            target = factories.resolve_target({"factory_name": "f1x"})
        self.assertEqual(target, {"subscription_id": _SUB, "resource_group": "rg-found", "factory_name": "f1x"})

    def test_names_cannot_escape_the_snapshot_folder(self):
        from mcp_adf.tools import _checkpoints, factories

        for bad in ("../../etc", "a/b", "C:x", "..\\x"):
            with self.assertRaises(factories.TargetError):
                factories.resolve_target({"factory_name": bad, "resource_group": "rg", "subscription_id": _SUB})
            with self.assertRaises(ValueError):
                _checkpoints._snapshot_dir("pipelines", "f1x", bad)

    def test_old_service_principal_settings_fail_closed(self):
        server = _load_server()
        with mock.patch.dict(os.environ, {"ADF_CLIENT_SECRET": "x"}), self.assertRaises(SystemExit) as cm:
            server._check_renamed_settings()
        self.assertIn("AZURE_CLIENT_SECRET", str(cm.exception.code))


if __name__ == "__main__":
    unittest.main()
