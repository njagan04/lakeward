"""Global parameter writes never overwrite a change made after they read (issue #14)."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from azure.core.exceptions import HttpResponseError

from lakeward_adf.tools import _versioned, history
from lakeward_adf.tools import global_parameters as gp
from lakeward_core import checkpoints as cp
from lakeward_core import state

TARGET = dict(factory_name="f1", subscription_id="s", resource_group="rg")
LIVE = {"env": {"type": "String", "value": "prod"}, "db_host": {"type": "String", "value": "a"}}


def live_resource(properties, etag):
    return NS(etag=etag, serialize=lambda keep_readonly=True: {"properties": properties})


class GlobalParameterEtagTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for patcher in (
            mock.patch.object(state, "DIR", Path(tmp.name)),
            mock.patch.object(gp, "_client"),
            # the shared history tools call the same client
            mock.patch.object(_versioned, "_client", new_callable=lambda: gp._client),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = gp._client.return_value
        self.client.global_parameters.get.return_value = live_resource(LIVE, '"etag-1"')
        self.client.global_parameters.create_or_update.side_effect = lambda rg, f, n, res, headers: live_resource(
            {**LIVE, "env": {"type": "String", "value": "dev"}}, '"etag-2"'
        )

    def update(self):
        return gp.update_global_parameter_definition(
            global_parameter_name="env",
            definition={"type": "String", "value": "dev"},
            reason="r",
            change_summary="c",
            **TARGET,
        )

    def test_write_sends_the_etag_it_read(self):
        self.assertNotIn("error", self.update())
        headers = self.client.global_parameters.create_or_update.call_args.kwargs["headers"]
        self.assertEqual(headers, {"If-Match": '"etag-1"'})

    def test_write_uses_the_etag_of_the_read_it_snapshotted(self):
        # Someone edits the set after our read: a second read would hide that edit.
        self.client.global_parameters.get.side_effect = [
            live_resource(LIVE, '"etag-1"'),
            live_resource(LIVE, '"etag-other"'),
        ]
        self.update()
        self.assertEqual(self.client.global_parameters.get.call_count, 1)
        headers = self.client.global_parameters.create_or_update.call_args.kwargs["headers"]
        self.assertEqual(headers, {"If-Match": '"etag-1"'})

    def test_back_sends_the_etag_it_read(self):
        self.update()
        self.client.global_parameters.get.reset_mock()
        history.back_definition("global_parameter", "env", reason="undo", **TARGET)
        self.assertEqual(self.client.global_parameters.get.call_count, 1)
        headers = self.client.global_parameters.create_or_update.call_args.kwargs["headers"]
        self.assertEqual(headers, {"If-Match": '"etag-1"'})

    def test_concurrent_change_is_a_conflict_and_changes_nothing(self):
        error = HttpResponseError(message="Precondition Failed")
        error.status_code = 412
        self.client.global_parameters.create_or_update.side_effect = error
        result = self.update()
        self.assertEqual(result["error"], "conflict")
        names = [e["state_name"] for e in cp.list_snapshots("globalparameter", "f1", "env")]
        self.assertEqual(names, ["initial"])  # the baseline, but no "updated" checkpoint

    def test_never_deletes_without_an_etag(self):
        self.assertEqual(gp._delete_all(self.client, "rg", "f1", LIVE, None)["error"], "conflict")
        self.assertIsNone(gp._delete_all(self.client, "rg", "f1", {}, None))  # nothing there
        self.client.global_parameters.delete.assert_not_called()
        gp._delete_all(self.client, "rg", "f1", LIVE, '"etag-1"')
        self.assertEqual(self.client.global_parameters.delete.call_args.kwargs["headers"], {"If-Match": '"etag-1"'})

    def test_first_parameter_requires_that_none_exist_yet(self):
        self.client.global_parameters.get.side_effect = gp.ResourceNotFoundError("none")
        gp.create_global_parameter(
            global_parameter_name="env", definition={"type": "String", "value": "dev"}, reason="r", **TARGET
        )
        headers = self.client.global_parameters.create_or_update.call_args.kwargs["headers"]
        self.assertEqual(headers, {"If-None-Match": "*"})


if __name__ == "__main__":
    unittest.main()
