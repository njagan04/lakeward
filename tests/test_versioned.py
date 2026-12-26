"""The shared history tools: a refused create leaves no history; rollback moves to a named state."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from azure.core.exceptions import ResourceNotFoundError

from mcp_adf.tools import _checkpoints as cp
from mcp_adf.tools import _versioned, datasets, pipelines

DEFINITION = {"type": "Json", "linkedServiceName": {"referenceName": "ls", "type": "LinkedServiceReference"}}
TARGET = dict(dataset_name="d1", factory_name="f1", subscription_id="s", resource_group="rg")


class VersionedTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for patcher in (
            mock.patch.object(cp, "_SNAPSHOT_DIR", Path(tmp.name)),
            mock.patch.object(_versioned, "_client"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.ops = _versioned._client.return_value.datasets
        self.ops.get.side_effect = ResourceNotFoundError("missing")
        self.ops.create_or_update.side_effect = lambda rg, f, n, resource: resource

    def states(self):
        return [e["state_name"] for e in cp._list_snapshots("dataset", "f1", "d1")]

    def test_refused_create_leaves_no_history(self):
        ops = _versioned._client.return_value.pipelines
        ops.get.side_effect = ResourceNotFoundError("missing")
        miscased = {"activities": [{"name": "w", "type": "Wait", "typeProperties": {"wait_time_in_seconds": 5}}]}
        result = pipelines.create_pipeline(
            pipeline_name="p1",
            factory_name="f1",
            subscription_id="s",
            resource_group="rg",
            definition=miscased,
            reason="r",
        )
        self.assertIn("error", result)
        ops.create_or_update.assert_not_called()
        self.assertEqual(cp._list_snapshots("pipeline", "f1", "p1"), [])

    def test_create_takes_a_studio_export_and_records_two_states(self):
        result = datasets.create_dataset(**TARGET, definition={"name": "x", "properties": DEFINITION}, reason="r")
        self.assertTrue(result["created"])
        self.assertEqual(self.states(), ["before-creation", "created"])

    def test_create_refuses_an_existing_name(self):
        self.ops.get.side_effect = None
        self.ops.get.return_value.serialize.return_value = {"properties": DEFINITION}
        self.assertEqual(
            datasets.create_dataset(**TARGET, definition=DEFINITION, reason="r")["error"], "dataset_already_exists"
        )

    def test_rollback_to_before_creation_asks_then_deletes(self):
        datasets.create_dataset(**TARGET, definition=DEFINITION, reason="r")
        self.ops.get.side_effect = None
        self.ops.get.return_value.serialize.return_value = {"properties": DEFINITION}
        asked = datasets.rollback_dataset_definition(**TARGET, reason="undo", state_name="before-creation")
        self.assertTrue(asked["requires_confirmation"])
        self.ops.delete.assert_not_called()
        done = datasets.rollback_dataset_definition(
            **TARGET, reason="undo", state_name="before-creation", confirm_delete=True
        )
        self.assertEqual(done["moved_to"], "before-creation")
        self.ops.delete.assert_called_once_with("rg", "f1", "d1")

    def test_rollback_to_an_unknown_state(self):
        result = datasets.rollback_dataset_definition(**TARGET, reason="undo", state_name="nope")
        self.assertEqual(result["error"], "state_not_found")


if __name__ == "__main__":
    unittest.main()
