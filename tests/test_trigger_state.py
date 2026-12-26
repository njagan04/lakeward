"""Starting or stopping a trigger is not an edit (issue #16)."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from mcp_adf.tools import _versioned, _checkpoints as cp
from mcp_adf.tools import triggers

DEFINITION = {
    "type": "ScheduleTrigger",
    "pipelines": [],
    "typeProperties": {"recurrence": {"frequency": "Day", "interval": 1, "startTime": "2026-01-01T00:00:00Z"}},
}


def resource(definition, state):
    return NS(etag="e1", serialize=lambda keep_readonly=True: {"properties": {**definition, "runtimeState": state}})


class TriggerStateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for patcher in (
            mock.patch.object(cp, "_SNAPSHOT_DIR", Path(tmp.name)),
            mock.patch.object(triggers, "_client"),
            # the shared history tools call the same client
            mock.patch.object(_versioned, "_client", new_callable=lambda: triggers._client),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = triggers._client.return_value

    def test_start_then_update_records_no_outside_edit(self):
        # Created (stored as Stopped), then started outside any edit.
        cp._push_snapshot(
            "trigger",
            "f1",
            "nightly",
            definition=triggers._KIND.stored({**DEFINITION, "runtimeState": "Stopped"}),
            reason="t",
            state_name="created",
        )
        self.client.triggers.get.return_value = resource(DEFINITION, "Started")
        changed = {
            **DEFINITION,
            "typeProperties": {"recurrence": {**DEFINITION["typeProperties"]["recurrence"], "interval": 2}},
        }
        self.client.triggers.create_or_update.return_value = resource(changed, "Started")
        result = triggers.update_trigger_definition(
            trigger_name="nightly",
            factory_name="f1",
            subscription_id="s",
            resource_group="rg",
            definition=changed,
            reason="r",
            change_summary="every 2 days",
        )
        self.assertNotIn("error", result)
        names = [e["state_name"] for e in cp._list_snapshots("trigger", "f1", "nightly")]
        self.assertNotIn("outside-edit", names)

    def test_start_and_stop_wait_and_report_the_new_state(self):
        for tool, begin, state in (
            (triggers.start_trigger, "begin_start", "Started"),
            (triggers.stop_trigger, "begin_stop", "Stopped"),
        ):
            self.client.triggers.get.return_value = NS(properties=NS(runtime_state=state))
            result = tool(
                trigger_name="nightly", factory_name="f1", subscription_id="s", resource_group="rg", reason="r"
            )
            getattr(self.client.triggers, begin).return_value.result.assert_called()
            self.assertEqual(result, {"name": "nightly", "reason": "r", "runtime_state": state})

    def test_snapshots_never_hold_runtime_state(self):
        self.assertNotIn("runtimeState", triggers._KIND.stored({**DEFINITION, "runtimeState": "Started"}))
        self.assertIsNone(triggers._KIND.stored(None))


if __name__ == "__main__":
    unittest.main()
