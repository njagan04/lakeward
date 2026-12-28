"""get_activity_run_history counts failures per activity and keeps the latest error."""

import unittest
from types import SimpleNamespace as NS
from unittest import mock

from lakeward_adf.tools import pipelines


def act(name, end, code, run_id):
    return NS(
        activity_name=name,
        status="Failed",
        activity_run_end=end,
        activity_run_start=None,
        activity_run_id=run_id,
        error={"errorCode": code, "failureType": "UserError", "target": name},
    )


class ActivityHistoryTest(unittest.TestCase):
    def test_counts_and_latest_error(self):
        client = mock.Mock()
        client.pipeline_runs.query_by_factory.return_value = NS(
            value=[
                NS(run_id="r2", status="Failed"),
                NS(run_id="r1", status="Failed"),
                NS(run_id="ok", status="Succeeded"),
            ],
            continuation_token=None,
        )
        per_run = {
            "r1": [act("Copy", "2026-12-01T10:00:00", "OldCode", "a1")],
            "r2": [
                act("Copy", "2026-12-02T10:00:00", "NewCode", "a2"),
                act("Lookup", "2026-12-02T10:00:00", "X", "a3"),
            ],
        }
        client.activity_runs.query_by_pipeline_run.side_effect = lambda rg, f, run_id, flt: NS(
            value=per_run[run_id], continuation_token=None
        )
        with mock.patch.object(pipelines, "_client", return_value=client):
            result = pipelines.get_activity_run_history(
                pipeline_name="p", factory_name="f", subscription_id="s", resource_group="rg"
            )
        self.assertEqual(result["runs_checked"], 2)
        copy = result["failed_activity_summary"][0]
        self.assertEqual(
            (copy["activity_name"], copy["failure_count"], copy["last_error_code"], copy["last_activity_run_id"]),
            ("Copy", 2, "NewCode", "a2"),
        )
        self.assertEqual(
            set(copy),
            {
                "activity_name",
                "failure_count",
                "last_error_code",
                "last_failure_type",
                "last_error_source",
                "last_activity_run_id",
                "last_failed_at",
            },
        )


if __name__ == "__main__":
    unittest.main()
