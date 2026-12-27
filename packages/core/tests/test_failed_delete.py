"""A delete that fails must not be reported as done or move the history cursor."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lakeward_core import checkpoints as cp
from lakeward_core import state

KIND, FACTORY, NAME = "globalparameter", "f1", "env"


class FailedDeleteTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.object(state, "DIR", Path(tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        cp.push_snapshot(
            KIND, FACTORY, NAME, definition=None, reason="t", state_name="before-creation", action="create"
        )
        cp.push_snapshot(
            KIND, FACTORY, NAME, definition={"type": "String", "value": "x"}, reason="t", state_name="created"
        )

    def back(self, delete_fn):
        return cp.navigate(
            KIND,
            FACTORY,
            NAME,
            "global_parameter_name",
            "back",
            "undo",
            True,
            delete_fn=delete_fn,
            apply_fn=lambda d: None,
            live_fn=lambda: {"type": "String", "value": "x"},
        )

    def cursor(self):
        return cp._read_cursor(KIND, FACTORY, NAME, cp.list_snapshots(KIND, FACTORY, NAME))

    def test_failed_delete_reports_the_error_and_keeps_the_cursor(self):
        result = self.back(lambda: {"error": "rejected"})
        self.assertEqual(result, {"error": "rejected"})
        self.assertEqual(self.cursor(), 2)

    def test_successful_delete_moves_the_cursor(self):
        result = self.back(lambda: None)
        self.assertTrue(result["deleted"])
        self.assertEqual(self.cursor(), 1)


if __name__ == "__main__":
    unittest.main()
