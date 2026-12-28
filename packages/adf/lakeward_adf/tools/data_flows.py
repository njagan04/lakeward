from azure.mgmt.datafactory.models import DataFlowResource

from lakeward_adf.tools._shared import _client, _to_wire_dict
from lakeward_adf.tools._versioned import Kind, tools

KIND = Kind("data flow", "data_flow_name", DataFlowResource)
create_data_flow, update_data_flow_definition = tools(KIND)


def list_data_flows(
    factory_name: str,
    subscription_id: str,
    resource_group: str,
) -> dict:
    """Factory-wide data flow sweep — name and type (e.g. MappingDataFlow) for each."""
    client = _client(subscription_id)
    data_flows = client.data_flows.list_by_factory(resource_group, factory_name)
    return {
        "data_flows": [
            {
                "name": df.name,
                "type": df.properties.type if df.properties else "unknown",
            }
            for df in data_flows
        ]
    }


def get_data_flow_definition(
    data_flow_name: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
) -> dict:
    """
    Full Mapping Data Flow definition (sources, sinks, transformation script). Pipeline
    definition tools only show that an activity references a data flow by name — this is
    the only way to see (and diagnose schema drift or logic failures inside) the
    transformation graph itself. Feed the returned dict back into
    update_data_flow_definition (with edits applied) to apply a fix.
    """
    client = _client(subscription_id)
    data_flow = client.data_flows.get(resource_group, factory_name, data_flow_name)
    return _to_wire_dict(data_flow)
