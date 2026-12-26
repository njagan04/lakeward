"""The shared history tools: a refused create leaves no history; rollback moves to a named state."""

import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from azure.core.exceptions import ResourceNotFoundError

from mcp_adf import schemas
from mcp_adf.tools import _checkpoints as cp
from mcp_adf.tools import _versioned, datasets, history, pipelines

DEFINITION = {"type": "Json", "linkedServiceName": {"referenceName": "ls", "type": "LinkedServiceReference"}}
TARGET = dict(factory_name="f1", subscription_id="s", resource_group="rg")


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
        result = datasets.create_dataset(
            dataset_name="d1", **TARGET, definition={"name": "x", "properties": DEFINITION}, reason="r"
        )
        self.assertTrue(result["created"])
        self.assertEqual(self.states(), ["before-creation", "created"])

    def test_create_refuses_an_existing_name(self):
        self.ops.get.side_effect = None
        self.ops.get.return_value.serialize.return_value = {"properties": DEFINITION}
        self.assertEqual(
            datasets.create_dataset(dataset_name="d1", **TARGET, definition=DEFINITION, reason="r")["error"],
            "dataset_already_exists",
        )

    def test_rollback_to_before_creation_asks_then_deletes(self):
        datasets.create_dataset(dataset_name="d1", **TARGET, definition=DEFINITION, reason="r")
        self.ops.get.side_effect = None
        self.ops.get.return_value.serialize.return_value = {"properties": DEFINITION}
        asked = history.rollback_definition("dataset", "d1", **TARGET, reason="undo", state_name="before-creation")
        self.assertTrue(asked["requires_confirmation"])
        self.ops.delete.assert_not_called()
        done = history.rollback_definition(
            "dataset", "d1", **TARGET, reason="undo", state_name="before-creation", confirm_delete=True
        )
        self.assertEqual(done["moved_to"], "before-creation")
        self.ops.delete.assert_called_once_with("rg", "f1", "d1")

    def test_changes_at_the_same_time_keep_the_history_right(self):
        live, kind = {"v": 0}, history._KINDS["dataset"]

        def read(*_):
            time.sleep(0.002)
            return dict(live)

        def write(*args):
            time.sleep(0.002)
            live.update(args[-1])
            return None, mock.Mock(etag="e", definition=args[-1])

        def change(i):
            datasets.update_dataset_definition(
                dataset_name="d1", definition={"v": i}, reason="r", change_summary=f"c{i}", **TARGET
            )

        with (
            mock.patch.object(kind, "read", read),
            mock.patch.object(kind, "write", write),
            mock.patch.object(kind, "written", lambda resource, name: resource.definition),
            ThreadPoolExecutor(6) as pool,
        ):
            list(pool.map(change, range(1, 7)))
        entries = cp._list_snapshots("dataset", "f1", "d1")
        self.assertEqual([e["sequence"] for e in entries], list(range(1, 8)))  # the initial state and six changes
        self.assertNotIn("outside-edit", self.states())
        self.assertEqual(entries[-1]["hash"], cp._hash_definition(live))

    def test_rollback_to_an_unknown_state(self):
        result = history.rollback_definition("dataset", "d1", **TARGET, reason="undo", state_name="nope")
        self.assertEqual(result["error"], "state_not_found")

    def test_every_resource_type_the_schema_offers_undoes_and_redoes(self):
        offered = next(t for t in schemas.TOOLS if t.name == "back_definition").inputSchema["properties"]
        self.assertEqual(offered["resource_type"]["enum"], list(history._KINDS))
        for resource_type, kind in history._KINDS.items():
            for state in ("one", "two"):
                cp._push_snapshot(kind.key, "f1", "x", definition={"v": state}, reason="r", state_name=state)
            with (
                self.subTest(resource_type),
                mock.patch.object(kind, "read", return_value={"v": "two"}),
                mock.patch.object(kind, "write", return_value=(None, None)) as write,
            ):
                call = dict(reason="r", **TARGET)
                self.assertEqual(history.back_definition(resource_type, "x", **call)["moved_to"], "one")
                self.assertEqual(write.call_args.args[-1], {"v": "one"})
                kind.read.return_value = {"v": "one"}
                self.assertEqual(history.forward_definition(resource_type, "x", **call)["moved_to"], "two")
                listed = history.list_snapshots(resource_type, "x", **TARGET)
                self.assertEqual([listed[kind.arg], len(listed["states"])], ["x", 2])


if __name__ == "__main__":
    unittest.main()
