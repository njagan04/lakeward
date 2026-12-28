"""Edits made outside the server are snapshotted before any write can overwrite them."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lakeward_core import checkpoints as cp
from lakeward_core import state

KIND, FACTORY, NAME = "pipeline", "f1", "load_sales"
A = {"activities": [{"name": "a"}]}
B = {"activities": [{"name": "b"}]}
STUDIO_EDIT = {"activities": [{"name": "edited in ADF Studio"}]}


class DriftTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.object(state, "DIR", Path(tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def push(self, definition, name):
        cp.push_snapshot(KIND, FACTORY, NAME, definition=definition, reason="t", state_name=name)

    def names(self):
        return [e["state_name"] for e in cp.list_snapshots(KIND, FACTORY, NAME)]

    def test_no_history_records_nothing(self):
        cp._record_drift(KIND, FACTORY, NAME, STUDIO_EDIT)
        self.assertEqual(self.names(), [])

    def test_unchanged_records_nothing(self):
        self.push(A, "a")
        cp._record_drift(KIND, FACTORY, NAME, A)
        self.assertEqual(self.names(), ["a"])

    def test_outside_edit_is_snapshotted(self):
        self.push(A, "a")
        cp._record_drift(KIND, FACTORY, NAME, STUDIO_EDIT)
        self.assertEqual(self.names(), ["a", "outside-edit"])
        self.assertEqual(cp._find_snapshot(KIND, FACTORY, NAME, "outside-edit")["definition"], STUDIO_EDIT)

    def test_outside_delete_is_recorded(self):
        self.push(A, "a")
        cp._record_drift(KIND, FACTORY, NAME, None)
        self.assertEqual(cp.list_snapshots(KIND, FACTORY, NAME)[-1]["action"], "create")

    def test_compares_with_the_cursor_not_the_newest(self):
        self.push(A, "a")
        self.push(B, "b")
        cp._write_cursor(KIND, FACTORY, NAME, 1)  # after back_definition: live should be A
        cp._record_drift(KIND, FACTORY, NAME, A)
        self.assertEqual(self.names(), ["a", "b"])

    def test_baseline_records_drift_on_update(self):
        self.push(A, "a")
        cp.ensure_baseline(KIND, FACTORY, NAME, STUDIO_EDIT, reason="update")
        self.assertEqual(self.names(), ["a", "outside-edit"])

    def test_back_keeps_the_outside_edit(self):
        self.push(A, "a")
        applied = []
        result = cp.navigate(
            KIND,
            FACTORY,
            NAME,
            "pipeline_name",
            "back",
            "undo",
            False,
            delete_fn=lambda: None,
            apply_fn=lambda d: applied.append(d),
            live_fn=lambda: STUDIO_EDIT,
        )
        self.assertEqual(result["moved_to"], "a")
        self.assertEqual(applied, [A])
        self.assertEqual(cp._find_snapshot(KIND, FACTORY, NAME, "outside-edit")["definition"], STUDIO_EDIT)

    def test_an_older_outside_edit_can_be_restored_after_another_one(self):
        """Also in two calls, the question and the yes: the first already saves the newer edit."""
        self.push(A, "a")
        cp.ensure_baseline(KIND, FACTORY, NAME, STUDIO_EDIT, reason="update")
        self.push(B, "b")
        applied = []

        def move(apply_fn):
            return cp.navigate(
                KIND,
                FACTORY,
                NAME,
                "pipeline_name",
                None,
                "undo",
                False,
                delete_fn=lambda: None,
                apply_fn=apply_fn,
                live_fn=lambda: {"activities": [{"name": "edited again"}]},
                state_name="outside-edit",
            )

        asked = move(lambda d: {"requires_confirmation": True})
        self.assertEqual(asked["target_state"], "outside-edit")
        move(applied.append)
        self.assertEqual(applied, [STUDIO_EDIT])
        self.assertEqual(self.names(), ["a", "outside-edit", "b", "outside-edit-2"])


if __name__ == "__main__":
    unittest.main()
