"""The history and the audit log can be opened only by the user running the server."""

import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lakeward_adf import audit


class StateFolderTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / "state"
        self.enterContext(mock.patch.object(audit, "_LOG_DIR", self.state / "_logs"))
        self.enterContext(mock.patch.object(audit, "SNAPSHOT_DIR", self.state / "_snapshot"))

    @unittest.skipIf(os.name == "nt", "Windows has no file modes")
    def test_new_and_existing_folders_are_owner_only(self):
        (self.state / "_snapshot").mkdir(parents=True)
        (self.state / "_snapshot").chmod(0o755)
        self.state.chmod(0o755)
        audit.restrict_state()
        modes = {f.name: f.stat().st_mode & 0o777 for f in (self.state, *self.state.iterdir())}
        self.assertEqual(modes, {"state": 0o755, "_logs": 0o700, "_snapshot": 0o700})

    def test_a_disk_that_refuses_does_not_stop_the_server(self):
        self.state.write_text("a file where the folder should be")
        with contextlib.redirect_stderr(io.StringIO()) as said:
            audit.restrict_state()
        self.assertEqual(said.getvalue().count("couldn't restrict"), 2)


if __name__ == "__main__":
    unittest.main()
