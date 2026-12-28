"""list_activity_runs and get_activity_run_io read the same activity runs of a pipeline run."""

import unittest
from types import SimpleNamespace as NS
from unittest import mock

from lakeward_adf.tools import pipelines

TARGET = dict(factory_name="f", subscription_id="s", resource_group="rg")
A1 = NS(
    activity_run_id="a1",
    activity_name="Copy",
    activity_type="Copy",
    status="Failed",
    activity_run_start="s",
    activity_run_end="e",
    duration_in_ms=5,
    additional_properties=None,
    input={"q": 1},
    output={"rows": 0},
    error={},
)


class ActivityRunsTest(unittest.TestCase):
    def setUp(self):
        self.client = mock.Mock()
        self.client.activity_runs.query_by_pipeline_run.return_value = NS(value=[A1], continuation_token=None)
        patcher = mock.patch.object(pipelines, "_client", return_value=self.client)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_list_and_io_of_one_run(self):
        listed = pipelines.list_activity_runs(run_id="r1", **TARGET)["activities"]
        self.assertEqual([a["activity_run_id"] for a in listed], ["a1"])
        self.assertEqual(pipelines.get_activity_run_io(activity_run_id="a1", run_id="r1", **TARGET)["input"], {"q": 1})
        self.assertEqual(
            pipelines.get_activity_run_io(activity_run_id="zz", run_id="r1", **TARGET)["error"],
            "activity_run_not_found",
        )
        run_ids = {c.args[2] for c in self.client.activity_runs.query_by_pipeline_run.call_args_list}
        self.assertEqual(run_ids, {"r1"})


if __name__ == "__main__":
    unittest.main()
