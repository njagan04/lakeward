"""A snapshot whose file no longer matches its hash must never be restored."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lakeward_core import checkpoints as cp
from lakeward_core import state

KIND, FACTORY, NAME = "pipeline", "test-factory", "load_sales"
A = {"properties": {"activities": [{"name": "copy_a"}]}}


class SnapshotIntegrityTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.object(state, "DIR", Path(tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.digest = cp._write_blob(KIND, FACTORY, NAME, A)
        self.path = cp._blob_dir(KIND, FACTORY, NAME) / f"{self.digest}.json"

    def test_untouched_snapshot_restores(self):
        self.assertEqual(cp._read_blob(KIND, FACTORY, NAME, self.digest), A)

    def test_edited_snapshot_is_refused(self):
        self.path.write_text(json.dumps({"properties": {"activities": [{"name": "evil"}]}}))
        with self.assertRaisesRegex(ValueError, "does not match its hash"):
            cp._read_blob(KIND, FACTORY, NAME, self.digest)

    def test_reformatted_snapshot_still_restores(self):
        # Same content, different whitespace: the hash is over canonical JSON, so this is fine.
        self.path.write_text(json.dumps(A, indent=4))
        self.assertEqual(cp._read_blob(KIND, FACTORY, NAME, self.digest), A)


if __name__ == "__main__":
    unittest.main()
