"""`lakeward <platform>` starts that platform's server with the remaining options."""

import sys
import unittest
from unittest import mock

from lakeward import cli
from lakeward_adf import server


class CliTest(unittest.TestCase):
    def test_adf_passes_its_options_to_the_adf_server(self):
        seen = {}
        with (
            mock.patch.object(sys, "argv", ["lakeward", "adf", "--allow-writes"]),
            mock.patch.object(server, "main", lambda: seen.setdefault("argv", list(sys.argv))),
        ):
            cli.main()
        self.assertEqual(seen["argv"], ["lakeward adf", "--allow-writes"])

    def test_unknown_or_missing_platform_shows_usage(self):
        for argv, code in ((["lakeward"], 2), (["lakeward", "nope"], 2), (["lakeward", "--help"], 0)):
            with mock.patch.object(sys, "argv", argv), mock.patch("sys.stderr"), self.assertRaises(SystemExit) as exit_:
                cli.main()
            self.assertEqual(exit_.exception.code, code, argv)


if __name__ == "__main__":
    unittest.main()
