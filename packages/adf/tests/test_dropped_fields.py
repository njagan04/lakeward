"""The validator that refuses definitions whose nested fields the SDK would silently drop."""

import copy
import unittest

import azure.mgmt.datafactory.models as models

from lakeward_adf.tools import _shared


def nested(activity):
    """`activity` inside an IfCondition of a pipeline."""
    branch = {"name": "if", "type": "IfCondition", "typeProperties": {"ifTrueActivities": [activity]}}
    return {"activities": [branch]}


class DroppedFieldsTest(unittest.TestCase):
    def test_nested_miscased_field_is_refused_and_input_untouched(self):
        raw = nested({"name": "w", "type": "Wait", "typeProperties": {"wait_time_in_seconds": 1}})
        before = copy.deepcopy(raw)
        error = _shared._reject_if_dropped_fields(raw, models.PipelineResource, "pipeline")
        self.assertEqual(len(error["warnings"]), 1)
        self.assertIn('"wait_time_in_seconds"', error["warnings"][0])
        self.assertEqual(raw, before)  # losing "type" here once wiped a real data flow

    def test_a_value_the_sdk_rejects_does_not_hide_a_miscased_field(self):
        raw = nested({"name": "w", "type": "Wait", "dependsOn": "oops", "typeProperties": {"wait_time_in_seconds": 1}})
        self.assertIsNotNone(_shared._reject_if_dropped_fields(raw, models.PipelineResource, "pipeline"))

    def test_every_subtype_resolves_by_its_own_discriminator(self):
        # Not always "type": a Web linked service is told apart by "authenticationType".
        for base in vars(models).values():
            if not isinstance(base, type):
                continue
            for attr, subtypes in vars(base).get("_subtype_map", {}).items():
                wire_key = base._attribute_map[attr]["key"]
                for value, name in subtypes.items():
                    with self.subTest(base=base.__name__, value=value):
                        found = _shared._resolve_concrete_class(base, {wire_key: value})
                        self.assertIs(found, getattr(models, name))

    def test_unusable_type_falls_back_to_the_base_class(self):
        for raw in ({}, {"type": None}, {"type": "Nope"}, {"type": "wait"}, {"type": 5}, {"type": []}, {"type": {}}):
            with self.subTest(raw=raw):
                self.assertIs(_shared._resolve_concrete_class(models.Activity, raw), models.Activity)


if __name__ == "__main__":
    unittest.main()
