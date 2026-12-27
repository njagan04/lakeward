"""The history and the audit log can be opened only by the user running the server."""

import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lakeward_core import state


class StateFolderTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / "state"
        self.enterContext(mock.patch.object(state, "DIR", self.state))

    @unittest.skipIf(os.name == "nt", "Windows has no file modes")
    def test_new_and_existing_folders_are_owner_only(self):
        (self.state / "_snapshot").mkdir(parents=True)
        (self.state / "_snapshot").chmod(0o755)
        self.state.chmod(0o755)
        state.restrict()
        modes = {f.name: f.stat().st_mode & 0o777 for f in (self.state, *self.state.iterdir())}
        self.assertEqual(modes, {"state": 0o755, "_logs": 0o700, "_snapshot": 0o700})

    def test_a_disk_that_refuses_does_not_stop_the_server(self):
        self.state.write_text("a file where the folder should be")
        with contextlib.redirect_stderr(io.StringIO()) as said:
            state.restrict()
        self.assertEqual(said.getvalue().count("couldn't restrict"), 2)

    def test_a_folder_of_another_user_stops_the_server(self):
        with (
            mock.patch.object(Path, "chmod", side_effect=PermissionError("not the owner")),
            self.assertRaisesRegex(SystemExit, "belongs to another user"),
        ):
            state.restrict()


if __name__ == "__main__":
    unittest.main()
