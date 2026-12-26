from azure.mgmt.datafactory.models import RunQueryFilter, TriggerResource

from mcp_adf.tools._shared import _all_runs, _client, _recent, _to_wire_dict
from mcp_adf.tools._versioned import Kind, tools


class _Trigger(Kind):
    def stored(self, definition: dict | None) -> dict | None:
        """
        Without runtimeState (Started/Stopped): start_trigger and stop_trigger change that
        state without being an edit, and restoring a definition never starts or stops a
        trigger, so keeping it would make the next write record a false "outside-edit".
        """
        if isinstance(definition, dict):
            return {k: v for k, v in definition.items() if k != "runtimeState"}
        return definition


KIND = _Trigger("trigger", "trigger_name", TriggerResource)
create_trigger, update_trigger_definition = tools(KIND)


def get_trigger(
    trigger_name: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
) -> dict:
    """Read-only. Whether a trigger is Started/Stopped/Disabled, and its full definition: the
    editable input to update_trigger_definition."""
    client = _client(subscription_id)
    trigger = client.triggers.get(resource_group, factory_name, trigger_name)
    if trigger is None or trigger.properties is None:
        return {"name": trigger_name, "runtime_state": "unknown"}
    return {
        "name": trigger_name,
        "type": trigger.properties.type,
        "runtime_state": trigger.properties.runtime_state,
        "definition": KIND.stored(_to_wire_dict(trigger)),
    }


def _set_state(begin, client, resource_group: str, factory_name: str, trigger_name: str, reason: str) -> dict:
    """Run begin_start / begin_stop to completion and report the trigger's new state."""
    begin(resource_group, factory_name, trigger_name).result()
    trigger = client.triggers.get(resource_group, factory_name, trigger_name)
    runtime_state = trigger.properties.runtime_state if trigger and trigger.properties else None
    return {"name": trigger_name, "reason": reason, "runtime_state": runtime_state}


def start_trigger(
    trigger_name: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
    reason: str,
) -> dict:
    """Starts a stopped/disabled trigger."""
    client = _client(subscription_id)
    return _set_state(client.triggers.begin_start, client, resource_group, factory_name, trigger_name, reason)


def stop_trigger(
    trigger_name: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
    reason: str,
) -> dict:
    """
    Stops a running trigger. Inverse of start_trigger — needed if a trigger is misfiring
    after a fix and needs to be paused before it does more damage.
    """
    client = _client(subscription_id)
    return _set_state(client.triggers.begin_stop, client, resource_group, factory_name, trigger_name, reason)


def list_triggers(
    factory_name: str,
    subscription_id: str,
    resource_group: str,
) -> dict:
    """Factory-wide trigger sweep — every trigger's name and runtime state in one call."""
    client = _client(subscription_id)
    triggers = client.triggers.list_by_factory(resource_group, factory_name)
    return {
        "triggers": [
            {
                "name": t.name,
                "type": getattr(t.properties, "type", None),
                "runtime_state": getattr(t.properties, "runtime_state", None),
            }
            for t in triggers
        ]
    }


def get_trigger_run_history(
    trigger_name: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
    days: int = 7,
) -> dict:
    """
    Trigger-run history — distinct from pipeline-run history. Needed for tumbling-window
    and event triggers, where the trigger run (not the pipeline run) is the unit that can
    fail, be rerun, or be cancelled independently of the pipeline it invokes.
    """
    client = _client(subscription_id)
    run_filter = _recent(
        days=days, filters=[RunQueryFilter(operand="TriggerName", operator="Equals", values=[trigger_name])]
    )
    runs = _all_runs(
        lambda p: client.trigger_runs.query_by_factory(resource_group, factory_name, p),
        run_filter,
        "TriggerRunTimestamp",
    )
    return {
        "runs": [
            {
                "trigger_run_id": r.trigger_run_id,
                "trigger_name": r.trigger_name,
                "status": r.status,
                "message": r.message,
                "timestamp": str(r.trigger_run_timestamp),
            }
            for r in runs
            if r.trigger_name == trigger_name
        ]
    }


def rerun_trigger_run(
    trigger_name: str,
    trigger_run_id: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
    reason: str,
) -> dict:
    """
    Reruns a specific trigger run. Needed for tumbling-window/event triggers that don't
    go through pipelines.create_run — rerun_pipeline can't retry these.
    """
    client = _client(subscription_id)
    client.trigger_runs.rerun(resource_group, factory_name, trigger_name, trigger_run_id)
    return {"trigger_name": trigger_name, "trigger_run_id": trigger_run_id, "reran": True, "reason": reason}


def cancel_trigger_run(
    trigger_name: str,
    trigger_run_id: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
    reason: str,
) -> dict:
    """Cancels a specific in-progress trigger run (tumbling-window/event triggers)."""
    client = _client(subscription_id)
    client.trigger_runs.cancel(resource_group, factory_name, trigger_name, trigger_run_id)
    return {"trigger_name": trigger_name, "trigger_run_id": trigger_run_id, "cancelled": True, "reason": reason}
