"""Snapshot and rollback engine: runs offline, no Azure access needed."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lakeward_core import checkpoints as cp
from lakeward_core import state

KIND, FACTORY, NAME = "pipeline", "test-factory", "load_sales"
A = {"properties": {"activities": [{"name": "copy_a"}]}}
B = {"properties": {"activities": [{"name": "copy_b"}]}}


class CheckpointEngineTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.object(state, "DIR", Path(tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def push(self, definition, state_name):
        return cp.push_snapshot(KIND, FACTORY, NAME, definition=definition, reason="test", state_name=state_name)

    def test_identical_content_reuses_one_blob(self):
        a1, _, a2 = self.push(A, "a"), self.push(B, "b"), self.push(A, "a-again")
        self.assertEqual(a1["hash"], a2["hash"])
        blobs = list(cp._blob_dir(KIND, FACTORY, NAME).glob("*.json"))
        self.assertEqual(len(blobs), 2)

    def test_list_snapshots_in_order(self):
        for definition, name in ((A, "a"), (B, "b"), (A, "a-again")):
            self.push(definition, name)
        entries = cp.list_snapshots(KIND, FACTORY, NAME)
        self.assertEqual([e["sequence"] for e in entries], [1, 2, 3])
        self.assertEqual([e["state_name"] for e in entries], ["a", "b", "a-again"])
        self.assertNotIn("definition", entries[0])

    def test_find_snapshot_by_state_name(self):
        self.push(A, "a")
        self.push(B, "b")
        found = cp._find_snapshot(KIND, FACTORY, NAME, "a")
        self.assertEqual(found["sequence"], 1)
        self.assertEqual(found["definition"], A)
        self.assertIsNone(cp._find_snapshot(KIND, FACTORY, NAME, "missing"))

    def test_reused_name_finds_newest(self):
        self.push(A, "same")
        self.push(B, "same")
        self.assertEqual(cp._find_snapshot(KIND, FACTORY, NAME, "same")["definition"], B)

    def test_cursor_moves_back_and_forward(self):
        self.push(A, "a")
        self.push(B, "b")
        entries = cp.list_snapshots(KIND, FACTORY, NAME)
        self.assertEqual(cp._read_cursor(KIND, FACTORY, NAME, entries), 2)

        back = cp._step_snapshot(KIND, FACTORY, NAME, "back")
        self.assertEqual((back["state_name"], back["definition"]), ("a", A))
        # Stepping alone never moves the cursor; the caller writes it after applying.
        self.assertEqual(cp._read_cursor(KIND, FACTORY, NAME, entries), 2)
        cp._write_cursor(KIND, FACTORY, NAME, back["sequence"])
        self.assertEqual(cp._read_cursor(KIND, FACTORY, NAME, entries), 1)

        self.assertEqual(cp._step_snapshot(KIND, FACTORY, NAME, "back"), {"error": "no_earlier_state_available"})
        self.assertEqual(cp._step_snapshot(KIND, FACTORY, NAME, "forward")["state_name"], "b")

    def test_history_from_v0_1_0_is_one_straight_line(self):
        for n in (1, 2, 3):
            self.push({"n": n}, f"s{n}")
        index = cp._index_path(KIND, FACTORY, NAME)
        entries = [json.loads(line) for line in index.read_text(encoding="utf-8").splitlines()]
        for entry in entries:
            del entry["parent"]  # v0.1.0 did not record it
        index.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
        cp._write_cursor(KIND, FACTORY, NAME, 2)
        self.assertEqual(cp._step_snapshot(KIND, FACTORY, NAME, "back")["state_name"], "s1")
        self.assertEqual(cp._step_snapshot(KIND, FACTORY, NAME, "forward")["state_name"], "s3")

    def test_new_push_moves_cursor_to_newest(self):
        self.push(A, "a")
        self.push(B, "b")
        cp._write_cursor(KIND, FACTORY, NAME, 1)
        self.push(A, "a-again")
        entries = cp.list_snapshots(KIND, FACTORY, NAME)
        self.assertEqual(cp._read_cursor(KIND, FACTORY, NAME, entries), 3)

    def test_create_entry_has_no_blob(self):
        entry = cp.push_snapshot(
            KIND, FACTORY, NAME, definition=None, reason="test", state_name="before-create", action="create"
        )
        self.assertIsNone(entry["hash"])
        self.assertIsNone(cp._find_snapshot(KIND, FACTORY, NAME, "before-create")["definition"])

    def test_no_history(self):
        self.assertEqual(cp.list_snapshots(KIND, FACTORY, NAME), [])
        self.assertEqual(cp._step_snapshot(KIND, FACTORY, NAME, "back"), {"error": "no_history"})


if __name__ == "__main__":
    unittest.main()
