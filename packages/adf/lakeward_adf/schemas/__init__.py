from lakeward_adf.schemas import (
    data_flows,
    datasets,
    factories,
    global_parameters,
    history,
    integration_runtimes,
    linked_services,
    pipelines,
    triggers,
)

# Tool schemas, assembled from each resource-type module in the same categorization
# as lakeward_adf.tools. Imported by server.py to build its list_tools() response.
_RESOURCE_TOOLS = (
    pipelines.TOOLS
    + linked_services.TOOLS
    + integration_runtimes.TOOLS
    + triggers.TOOLS
    + datasets.TOOLS
    + data_flows.TOOLS
    + global_parameters.TOOLS
    + history.TOOLS
)

# Every resource tool can target any factory the user's login can reach. All three are
# optional: the server resolves what's missing (see tools/factories.resolve_target).
_TARGET = {
    "factory_name": {"type": "string", "description": "From list_factories."},
    "resource_group": {"type": "string"},
    "subscription_id": {"type": "string"},
}
for _tool in _RESOURCE_TOOLS:
    _tool.inputSchema["properties"] = {**_TARGET, **_tool.inputSchema.get("properties", {})}

TOOLS = factories.TOOLS + _RESOURCE_TOOLS
