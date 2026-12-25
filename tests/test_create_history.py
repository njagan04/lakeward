"""Create attempts must only enter the rollback history after Azure accepts them."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from azure.core.exceptions import HttpResponseError, ResourceNotFoundError

from mcp_adf.tools import _checkpoints as cp
from mcp_adf.tools import _versioned, data_flows, datasets, global_parameters, linked_services, pipelines, triggers

TARGET = dict(factory_name="f1", subscription_id="s", resource_group="rg", reason="test")


class CreateHistoryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(mock.patch.object(cp, "_SNAPSHOT_DIR", Path(tmp.name)))
        self.client = mock.Mock()
        for module in (_versioned, pipelines, datasets, data_flows, triggers, linked_services, global_parameters):
            if hasattr(module, "_client"):
                self.enterContext(mock.patch.object(module, "_client", return_value=self.client))

    def test_rejected_writes_leave_no_history(self):
        cases = [
            ("pipeline", "pipeline_name", pipelines.create_pipeline, self.client.pipelines, {"activities": []}),
            ("dataset", "dataset_name", datasets.create_dataset, self.client.datasets, {"type": "Json"}),
            (
                "dataflow",
                "data_flow_name",
                data_flows.create_data_flow,
                self.client.data_flows,
                {"type": "MappingDataFlow"},
            ),
            ("trigger", "trigger_name", triggers.create_trigger, self.client.triggers, {"type": "ScheduleTrigger"}),
            (
                "linkedservice",
                "service_name",
                linked_services.create_linked_service,
                self.client.linked_services,
                {"type": "RestService"},
            ),
            (
                "globalparameter",
                "global_parameter_name",
                global_parameters.create_global_parameter,
                self.client.global_parameters,
                {"type": "String", "value": "dev"},
            ),
        ]
        for kind, arg, create, api, definition in cases:
            with self.subTest(kind=kind):
                api.get.side_effect = ResourceNotFoundError("absent")
                api.create_or_update.side_effect = HttpResponseError("rejected")
                with self.assertRaises(HttpResponseError):
                    create(**{arg: "new"}, definition=definition, **TARGET)
                api.create_or_update.assert_called_once()
                self.assertEqual(cp._list_snapshots(kind, "f1", "new"), [])
                self.assertFalse(cp._cursor_path(kind, "f1", "new").exists())

    def test_validation_failure_leaves_existing_history_untouched(self):
        self.client.linked_services.get.side_effect = ResourceNotFoundError("absent")
        target = ("linkedservice", "f1", "service")
        cp._push_snapshot(*target, definition=None, reason="previous", action="create", state_name="absent")
        before = cp._list_snapshots(*target)
        masked = {"type": "SecureString", "value": "**********"}
        result = linked_services.create_linked_service(
            service_name="service", definition={"password": masked}, **TARGET
        )
        self.assertEqual(result["error"], "masked_secret")
        self.client.linked_services.create_or_update.assert_not_called()
        self.assertEqual(cp._list_snapshots(*target), before)
        self.assertEqual(cp._read_cursor(*target, before), 1)

    def test_global_parameter_conflict_leaves_no_history(self):
        api = self.client.global_parameters
        api.get.side_effect = ResourceNotFoundError("absent")
        error = HttpResponseError("Precondition Failed")
        error.status_code = 412
        api.create_or_update.side_effect = error
        result = global_parameters.create_global_parameter(
            global_parameter_name="env", definition={"type": "String", "value": "dev"}, **TARGET
        )
        self.assertEqual(result["error"], "conflict")
        self.assertEqual(cp._list_snapshots("globalparameter", "f1", "env"), [])

    def test_invalid_snapshot_path_stops_the_write(self):
        api = self.client.pipelines
        api.get.side_effect = ResourceNotFoundError("absent")
        with self.assertRaises(ValueError):
            pipelines.create_pipeline(pipeline_name="bad/name", definition={"activities": []}, **TARGET)
        api.create_or_update.assert_not_called()

    def test_success_records_absence_then_the_created_definition(self):
        api = self.client.pipelines
        api.get.side_effect = ResourceNotFoundError("absent")
        api.create_or_update.return_value.serialize.return_value = {"properties": {"activities": []}}
        result = pipelines.create_pipeline(
            pipeline_name="new", definition={"activities": []}, state_name="first", **TARGET
        )
        self.assertEqual(result["saved_state_name"], "first")
        target = ("pipeline", "f1", "new")
        entries = cp._list_snapshots(*target)
        self.assertEqual(
            [(e["state_name"], e["action"]) for e in entries], [("before-creation", "create"), ("first", "exists")]
        )
        self.assertEqual(cp._read_cursor(*target, entries), 2)
        self.assertEqual(cp._find_snapshot(*target, "first")["definition"], {"activities": []})


if __name__ == "__main__":
    unittest.main()
