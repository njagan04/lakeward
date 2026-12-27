"""Run-history tools return the same row shape, list_pipeline_runs adding the pipeline name."""

import unittest
from types import SimpleNamespace as NS
from unittest import mock

from lakeward_adf.tools import pipelines

RUNS = [
    NS(
        pipeline_name="p",
        run_id="r1",
        status="Failed",
        run_start="s",
        run_end="e",
        invoked_by=NS(name="nightly", invoked_by_type="ScheduleTrigger"),
    ),
    NS(pipeline_name="p", run_id="r2", status="Succeeded", run_start="s", run_end="e", invoked_by=None),
]
TARGET = dict(factory_name="f", subscription_id="s", resource_group="rg")


class RunRowsTest(unittest.TestCase):
    def call(self, fn, **kw):
        client = mock.Mock()
        client.pipeline_runs.query_by_factory.return_value = NS(value=RUNS, continuation_token=None)
        with mock.patch.object(pipelines, "_client", return_value=client):
            return fn(**kw, **TARGET)["runs"]

    def test_rows(self):
        history = self.call(pipelines.get_pipeline_run_history, pipeline_name="p")
        self.assertEqual(
            history[0],
            {
                "run_id": "r1",
                "status": "Failed",
                "start": "s",
                "end": "e",
                "triggered_by": {"name": "nightly", "type": "ScheduleTrigger"},
            },
        )
        self.assertIsNone(history[1]["triggered_by"])
        listed = self.call(pipelines.list_pipeline_runs)
        self.assertEqual(listed[0], {"pipeline_name": "p", **history[0]})


if __name__ == "__main__":
    unittest.main()
