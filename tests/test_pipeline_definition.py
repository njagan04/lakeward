"""get_pipeline_definition shows which pipeline each ExecutePipeline activity runs."""

import unittest
from unittest import mock

from azure.mgmt.datafactory.models import PipelineResource

from mcp_adf.tools import pipelines


class PipelineDefinitionTest(unittest.TestCase):
    def test_execute_pipeline_reference_is_reported(self):
        resource = PipelineResource.deserialize(
            {
                "properties": {
                    "activities": [
                        {
                            "name": "RunChild",
                            "type": "ExecutePipeline",
                            "typeProperties": {"pipeline": {"referenceName": "child", "type": "PipelineReference"}},
                        },
                        {"name": "Wait1", "type": "Wait", "typeProperties": {"waitTimeInSeconds": 1}},
                    ]
                }
            }
        )
        resource.name = "parent"
        client = mock.Mock()
        client.pipelines.get.return_value = resource
        with mock.patch.object(pipelines, "_client", return_value=client):
            result = pipelines.get_pipeline_definition(
                pipeline_name="parent", factory_name="f", subscription_id="s", resource_group="rg"
            )
        self.assertEqual(
            result["activities"],
            [
                {"name": "RunChild", "type": "ExecutePipeline", "references_pipeline": "child"},
                {"name": "Wait1", "type": "Wait"},
            ],
        )


if __name__ == "__main__":
    unittest.main()
