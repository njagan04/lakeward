"""Azure calls that don't depend on each other run at the same time, with the results of one by one."""

import threading
import time
import unittest
from types import SimpleNamespace as NS
from unittest import mock

from azure.core.exceptions import HttpResponseError

from lakeward_adf.tools import factories, pipelines

ARGS = {"factory_name": "f", "subscription_id": "s", "resource_group": "rg"}
SUBS = ["s0", "s1", "s2", "s3"]


def failed(name, kind="Copy", child=None):
    return NS(
        activity_name=name,
        activity_type=kind,
        activity_run_id=f"id-{name}",
        status="Failed",
        error={"errorCode": name},
        output={"pipelineRunId": child, "pipelineName": f"p-{child}"} if child else None,
        activity_run_start=None,
        activity_run_end="2026-12-01",
    )


def together(count):
    """Blocks until `count` calls are in flight at once; one by one, it raises BrokenBarrierError."""
    return threading.Barrier(count, timeout=5).wait


class PipelineTest(unittest.TestCase):
    def call(self, tool, activity_runs, run_ids=("root",), **args):
        client = mock.Mock()
        client.pipeline_runs.query_by_factory.return_value = NS(
            value=[NS(run_id=r, status="Failed", run_end=None, run_start=None) for r in run_ids],
            continuation_token=None,
        )
        client.activity_runs.query_by_pipeline_run.side_effect = lambda rg, f, run_id, flt: NS(
            value=activity_runs(run_id), continuation_token=None
        )
        with mock.patch.object(pipelines, "_client", return_value=client):
            return tool(pipeline_name="p", **ARGS, **args)

    def error_of(self, activity_runs):
        return self.call(pipelines.get_activity_run_error, activity_runs, event_timestamp="2026-12-01T10:00:00")

    def test_failed_branches_overlap_and_keep_their_order(self):
        wait = together(3)

        def runs(run_id):
            if run_id == "root":
                return [failed(f"b{i}", "ExecutePipeline", f"c{i}") for i in range(3)] + [failed("own")]
            wait()
            time.sleep(0.05 if run_id == "c0" else 0)  # the primary branch finishes last
            return [failed(f"leaf-{run_id}")]

        result = self.error_of(runs)
        self.assertEqual(
            [b["leaf"]["activity_name"] for b in result["failed_branches"]], ["leaf-c0", "leaf-c1", "leaf-c2", "own"]
        )
        self.assertEqual([b["depth"] for b in result["failed_branches"]], [2, 2, 2, 1])
        self.assertEqual(result["leaf"]["activity_name"], "leaf-c0")

    def test_first_branch_error_is_raised(self):
        def runs(run_id):
            if run_id == "root":
                return [failed(f"b{i}", "ExecutePipeline", f"c{i}") for i in range(3)]
            time.sleep(0.05 if run_id == "c1" else 0)
            raise RuntimeError(run_id) if run_id != "c0" else HttpResponseError("c0")

        with self.assertRaisesRegex(HttpResponseError, "c0"):
            self.error_of(runs)

    def test_history_runs_overlap_and_a_failed_query_is_left_out(self):
        wait = together(3)

        def runs(run_id):
            wait()
            time.sleep(0.05 if run_id == "r0" else 0)
            if run_id == "r1":
                raise HttpResponseError("no")
            return [failed(f"only-{run_id}")]

        result = self.call(pipelines.get_activity_run_history, runs, ("r0", "r1", "r2"))
        self.assertEqual(result["runs_checked"], 3)
        self.assertEqual([a["activity_name"] for a in result["failed_activity_summary"]], ["only-r0", "only-r2"])


class SubscriptionTest(unittest.TestCase):
    def setUp(self):
        factories._FOUND.clear()
        self.addCleanup(factories._FOUND.clear)

    def patch(self, look):
        subs = mock.patch.object(factories, "_subscriptions", return_value=SUBS)
        found = mock.patch.object(factories, "_factories_in", side_effect=look)
        self.addCleanup(subs.stop)
        self.addCleanup(found.stop)
        return subs.start(), found.start()

    def test_list_overlaps_and_keeps_the_order(self):
        wait = together(len(SUBS))

        def look(sub):
            wait()
            time.sleep(0.05 if sub == "s0" else 0)
            if sub in ("s1", "s3"):
                raise HttpResponseError(f"no {sub}")
            return [{"factory_name": sub}]

        self.patch(look)
        self.assertEqual(
            factories.list_factories(),
            {
                "factories": [{"factory_name": "s0"}, {"factory_name": "s2"}],
                "skipped_subscriptions": [
                    {"subscription_id": "s1", "error": "no s1"},
                    {"subscription_id": "s3", "error": "no s3"},
                ],
            },
        )

    def test_other_errors_are_raised(self):
        self.patch(mock.Mock(side_effect=OSError("network down")))
        with self.assertRaisesRegex(OSError, "network down"):
            factories.list_factories()
        with self.assertRaisesRegex(OSError, "network down"):
            factories._locate("x", None)

    def test_preferred_subscription_is_searched_alone_first(self):
        subs, look = self.patch(lambda sub: [{"factory_name": "X", "resource_group": sub}])
        self.assertEqual(factories._locate("x", "s2"), ("s2", "s2"))
        look.assert_called_once_with("s2")
        subs.assert_not_called()

    def test_first_match_wins_over_a_faster_later_one(self):
        wait = together(3)

        def look(sub):
            if sub == "s2":  # the preferred one, searched before the others
                return []
            wait()
            if sub == "s0":
                raise HttpResponseError("no")
            time.sleep(0.05 if sub == "s1" else 0)
            return [{"factory_name": "X", "resource_group": sub}]

        self.patch(look)
        self.assertEqual(factories._locate("x", "s2"), ("s1", "s1"))


if __name__ == "__main__":
    unittest.main()
