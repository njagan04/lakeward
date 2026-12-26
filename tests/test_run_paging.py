"""Run queries read every page, newest first."""

import unittest
from types import SimpleNamespace as NS
from unittest import mock

from azure.mgmt.datafactory.models import RunFilterParameters

from mcp_adf.tools import _shared, triggers


def pages(*batches):
    """Fake query: returns the batches in order, each with a token to the next one."""
    calls = []

    def query(run_filter):
        calls.append((run_filter.continuation_token, run_filter.order_by[0].order_by))
        i = len(calls) - 1
        return NS(value=batches[i], continuation_token=f"t{i + 1}" if i + 1 < len(batches) else None)

    return query, calls


class RunPagingTest(unittest.TestCase):
    def test_follows_every_page_newest_first(self):
        query, calls = pages(["r1", "r2"], ["r3"], ["r4"])
        runs = _shared._all_runs(query, RunFilterParameters(last_updated_after=0, last_updated_before=1), "RunStart")
        self.assertEqual(runs, ["r1", "r2", "r3", "r4"])
        self.assertEqual(calls, [(None, "RunStart"), ("t1", "RunStart"), ("t2", "RunStart")])

    def test_stops_at_the_cap(self):
        query, _ = pages(["a"] * 3, ["b"] * 3, ["c"] * 3)
        with mock.patch.object(_shared, "_MAX_RUNS", 4):
            self.assertEqual(
                len(
                    _shared._all_runs(
                        query, RunFilterParameters(last_updated_after=0, last_updated_before=1), "RunStart"
                    )
                ),
                4,
            )

    def test_trigger_history_filters_on_the_server_and_pages(self):
        run = lambda name: NS(
            trigger_run_id="id",
            trigger_name=name,
            status="Failed",  # noqa: E731
            message="",
            trigger_run_timestamp="t",
        )
        query, calls = pages([run("nightly")], [run("nightly")])
        client = mock.Mock()
        client.trigger_runs.query_by_factory.side_effect = lambda rg, f, p: query(p)
        with mock.patch.object(triggers, "_client", return_value=client):
            result = triggers.get_trigger_run_history(
                trigger_name="nightly", factory_name="f", subscription_id="s", resource_group="rg"
            )
        self.assertEqual(len(result["runs"]), 2)
        sent = client.trigger_runs.query_by_factory.call_args.args[2]
        self.assertEqual(sent.filters[0].operand, "TriggerName")


if __name__ == "__main__":
    unittest.main()
