"""Event timestamps are converted to UTC, and the failed run behind an event is the one asked about."""

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from unittest import mock

from mcp_adf.tools import pipelines
from mcp_adf.tools.pipelines import _to_utc

UTC_0430 = datetime(2026, 12, 1, 4, 30, tzinfo=timezone.utc)


class TimestampTest(unittest.TestCase):
    def test_offset_is_converted(self):
        self.assertEqual(_to_utc("2026-12-01T10:00:00+05:30"), UTC_0430)

    def test_z_and_no_offset_are_utc(self):
        self.assertEqual(_to_utc("2026-12-01T04:30:00Z"), UTC_0430)
        self.assertEqual(_to_utc("2026-12-01T04:30:00"), UTC_0430)


T = datetime(2026, 12, 1, 4, 30, tzinfo=timezone.utc)  # the failure event, 10:00 IST
MIN = timedelta(minutes=1)


def run(run_id, start=None, end=None, status="Failed"):
    return NS(run_id=run_id, status=status, run_start=start, run_end=end)


class FailedRunSelectionTest(unittest.TestCase):
    # Selection rule and several cases build on Sonike's PR #18.
    def diagnose(self, *runs):
        client = mock.Mock()
        client.pipeline_runs.query_by_factory.return_value = NS(value=list(runs), continuation_token=None)
        client.activity_runs.query_by_pipeline_run.return_value = NS(value=[], continuation_token=None)
        with mock.patch.object(pipelines, "_client", return_value=client):
            return pipelines.get_activity_run_error(
                pipeline_name="nightly",
                factory_name="f",
                event_timestamp="2026-12-01T10:00:00+05:30",
                subscription_id="s",
                resource_group="rg",
            )["run_id"]

    def test_automatic_retry_after_the_event_is_not_the_failure(self):
        self.assertEqual(self.diagnose(run("retry", T + MIN, T + 3 * MIN), run("original", T - 4 * MIN, T)), "original")

    def test_later_failure_in_the_window_is_not_the_one_asked_about(self):
        self.assertEqual(self.diagnose(run("later", T + 10 * MIN, T + 12 * MIN), run("asked", T - 2 * MIN, T)), "asked")

    def test_tie_prefers_the_run_that_ended_first(self):
        self.assertEqual(self.diagnose(run("after", T, T + MIN), run("before", T - 3 * MIN, T - MIN)), "before")

    def test_successful_runs_are_ignored(self):
        self.assertEqual(
            self.diagnose(run("ok", T - MIN, T, status="Succeeded"), run("fail", T - 9 * MIN, T - 5 * MIN)), "fail"
        )

    def test_without_end_times_the_latest_run_started_before_the_event(self):
        self.assertEqual(self.diagnose(run("old", T - 20 * MIN), run("new", T - 3 * MIN), run("retry", T + MIN)), "new")

    def test_naive_times_are_utc_and_missing_times_fall_back(self):
        self.assertEqual(
            self.diagnose(run("naive", (T - 2 * MIN).replace(tzinfo=None), T.replace(tzinfo=None))), "naive"
        )
        self.assertEqual(self.diagnose(run("unknown")), "unknown")


if __name__ == "__main__":
    unittest.main()
