"""A linked service must never be written with ADF's secret mask in place of the secret."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lakeward_adf.tools import _versioned, history
from lakeward_adf.tools import linked_services as ls
from lakeward_core import checkpoints as cp
from lakeward_core import state

MASKED = {
    "type": "AzureSqlDatabase",
    "typeProperties": {
        "server": "x.database.windows.net",
        "password": {"type": "SecureString", "value": "**********"},
    },
}
TARGET = dict(factory_name="f1", subscription_id="s", resource_group="rg")


class MaskedSecretTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for patcher in (
            mock.patch.object(state, "DIR", Path(tmp.name)),
            mock.patch.object(ls, "_client"),
            # the shared history tools call the same client
            mock.patch.object(_versioned, "_client", new_callable=lambda: ls._client),
        ):
            self.addCleanup(patcher.stop)
            patcher.start()
        self.client = ls._client.return_value
        # Live linked service as ADF returns it: secrets masked, same as the snapshot.
        self.client.linked_services.get.return_value.serialize.return_value = {"properties": MASKED}

    def test_finds_masked_secret(self):
        self.assertEqual(ls._masked_secrets(MASKED), ["typeProperties.password"])
        real = {"typeProperties": {"password": {"type": "SecureString", "value": "Hunter2"}}}
        self.assertEqual(ls._masked_secrets(real), [])

    def test_rollback_to_masked_snapshot_changes_nothing(self):
        cp.push_snapshot("linkedservice", "f1", "sql", definition=MASKED, reason="t", state_name="initial")
        result = history.rollback_definition("linked_service", "sql", **TARGET, reason="undo", state_name="initial")
        self.assertEqual(result["error"], "masked_secret")
        self.client.linked_services.create_or_update.assert_not_called()

    def test_update_with_masked_secret_changes_nothing(self):
        result = ls.update_linked_service_definition(
            service_name="sql", **TARGET, definition=MASKED, reason="r", change_summary="c"
        )
        self.assertEqual(result["error"], "masked_secret")
        self.client.linked_services.create_or_update.assert_not_called()

    def test_back_to_masked_snapshot_changes_nothing(self):
        cp.push_snapshot("linkedservice", "f1", "sql", definition=MASKED, reason="t", state_name="a")
        cp.push_snapshot("linkedservice", "f1", "sql", definition={"type": "X"}, reason="t", state_name="b")
        self.client.linked_services.get.return_value.serialize.return_value = {"properties": {"type": "X"}}
        result = history.back_definition("linked_service", "sql", **TARGET, reason="undo")
        self.assertEqual(result["error"], "masked_secret")
        self.client.linked_services.create_or_update.assert_not_called()


if __name__ == "__main__":
    unittest.main()
