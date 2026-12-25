from azure.mgmt.datafactory.models import DatasetResource

from mcp_adf.tools._shared import _client, _to_wire_dict
from mcp_adf.tools._versioned import Kind, tools

(
    create_dataset,
    update_dataset_definition,
    list_dataset_snapshots,
    rollback_dataset_definition,
    back_dataset_definition,
    forward_dataset_definition,
) = tools(Kind("dataset", "dataset_name", DatasetResource))


def list_datasets(
    factory_name: str,
    subscription_id: str,
    resource_group: str,
) -> dict:
    """Factory-wide dataset sweep — name, type, and backing linked service for each."""
    client = _client(subscription_id)
    datasets = client.datasets.list_by_factory(resource_group, factory_name)
    return {
        "datasets": [
            {
                "name": d.name,
                "type": d.properties.type if d.properties else "unknown",
                "linked_service_name": (
                    getattr(d.properties.linked_service_name, "reference_name", None)
                    if d.properties and d.properties.linked_service_name
                    else None
                ),
            }
            for d in datasets
        ]
    }


def get_dataset_definition_raw(
    dataset_name: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
) -> dict:
    """
    Full dataset definition (schema, structure, linked service reference, parameters) —
    the evidence needed to diagnose `schema_drift` (source/sink no longer matches the
    dataset's declared schema). Feed the returned dict back into update_dataset_definition
    (with edits applied) to apply a fix.
    """
    client = _client(subscription_id)
    dataset = client.datasets.get(resource_group, factory_name, dataset_name)
    return _to_wire_dict(dataset)
