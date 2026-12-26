from mcp_adf.tools._shared import _client


def list_integration_runtimes(factory_name: str, subscription_id: str, resource_group: str) -> dict:
    """Every integration runtime defined in the factory. The built-in AutoResolveIntegrationRuntime
    is only listed by Azure once someone has defined it."""
    runtimes = _client(subscription_id).integration_runtimes.list_by_factory(resource_group, factory_name)
    return {
        "integration_runtimes": [
            {"name": r.name, "type": _type(r.properties), "description": r.properties.description} for r in runtimes
        ]
    }


def _type(properties) -> str:
    """SelfHosted, Azure or Azure-SSIS. Azure calls the last two both "Managed", but only SSIS
    ones are started and stopped, and cost money while they run."""
    if properties.type != "Managed":
        return properties.type
    return "Azure-SSIS" if properties.ssis_properties else "Azure"


def _node(node) -> dict:
    """One machine of a self-hosted runtime."""
    return {
        "name": node.node_name,
        "machine": node.machine_name,
        "status": node.status,
        "version": node.version,
        "version_status": node.version_status,
        "last_connected": str(node.last_connect_time),
        "last_started": str(node.last_start_time),
        "last_stopped": str(node.last_stop_time),
        "concurrent_jobs_limit": node.concurrent_jobs_limit,
    }


def get_integration_runtime_status(
    integration_runtime_name: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
) -> dict:
    """Read-only. Works for any integration runtime type (Azure, self-hosted, Azure-SSIS)."""
    client = _client(subscription_id)
    status = client.integration_runtimes.get_status(resource_group, factory_name, integration_runtime_name)
    props = status.properties
    result = {
        "name": integration_runtime_name,
        "type": getattr(props, "type", None),
        "state": getattr(props, "state", None),
    }
    if props.type == "SelfHosted":
        result |= {
            "version": props.version,
            "latest_version": props.latest_version,
            "auto_update": props.auto_update,
            "nodes": [_node(n) for n in props.nodes or []],
        }
    elif props.type == "Managed":
        problems = [*(props.other_errors or []), *(e for n in props.nodes or [] for e in n.errors or [])]
        result["errors"] = [{"time": str(e.time), "code": e.code, "message": e.message} for e in problems]
    return result


def start_integration_runtime(
    integration_runtime_name: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
    reason: str,
) -> dict:
    """
    Starts a stopped Azure-SSIS (ManagedReserved) integration runtime.

    Does NOT apply to self-hosted integration runtimes: a self-hosted IR is a Windows
    service on customer infrastructure with no remote-start API anywhere in this SDK.
    If get_integration_runtime_status shows a self-hosted IR as Offline/Limited, that is
    a human-only fix (someone must restart the on-prem service) — do not call this tool
    for that case, it will fail against the service.
    """
    return _switch("begin_start", integration_runtime_name, factory_name, subscription_id, resource_group, reason)


def stop_integration_runtime(
    integration_runtime_name: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
    reason: str,
) -> dict:
    """Stops a running Azure-SSIS integration runtime, which ends its cost and the packages it runs."""
    return _switch("begin_stop", integration_runtime_name, factory_name, subscription_id, resource_group, reason)


def _switch(operation: str, name: str, factory_name: str, subscription_id: str, resource_group: str, reason: str):
    """Asks Azure to start or stop, without waiting: it can take many minutes, longer than an
    MCP client waits for an answer. A refusal by Azure is still raised here."""
    runtimes = _client(subscription_id).integration_runtimes
    getattr(runtimes, operation)(resource_group, factory_name, name, polling=False)
    state = getattr(runtimes.get_status(resource_group, factory_name, name).properties, "state", None)
    return {"name": name, "requested": operation.removeprefix("begin_"), "state": state, "reason": reason}
