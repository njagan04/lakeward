"""Event timestamps with an offset are converted to UTC, not relabelled."""

import unittest
from datetime import datetime, timezone

from mcp_adf.tools.pipelines import _to_utc

UTC_0430 = datetime(2026, 12, 1, 4, 30, tzinfo=timezone.utc)


class TimestampTest(unittest.TestCase):
    def test_offset_is_converted(self):
        self.assertEqual(_to_utc("2026-12-01T10:00:00+05:30"), UTC_0430)

    def test_z_and_no_offset_are_utc(self):
        self.assertEqual(_to_utc("2026-12-01T04:30:00Z"), UTC_0430)
        self.assertEqual(_to_utc("2026-12-01T04:30:00"), UTC_0430)


if __name__ == "__main__":
    unittest.main()
