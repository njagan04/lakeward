from azure.core.exceptions import HttpResponseError, ResourceNotFoundError
from azure.mgmt.datafactory.models import GlobalParameterResource

from mcp_adf.tools._shared import _client, _reject_if_dropped_fields, _reject_if_miscased, _to_wire_dict
from mcp_adf.tools._versioned import Kind, tools

# ADF only allows ONE Global Parameters resource per factory, and its name must literally
# be "default" (confirmed live: any other name raises GlobalParameterNameNotAllowed) — all
# individual parameter names live as keys inside that single resource's `properties` dict,
# not as separate ADF resources. Every tool below therefore reads/writes the whole
# "default" resource and patches a single key in/out of its properties dict; there is no
# such thing as creating or deleting just one parameter's resource in isolation. The local
# checkpoint/rollback history in _checkpoints.py is unaffected by this — it's keyed by
# (factory_name, global_parameter_name) purely for this codebase's own bookkeeping,
# independent of what the real Azure resource is named.
_DEFAULT_RESOURCE_NAME = "default"


_CONFLICT = {
    "error": "conflict",
    "message": (
        "The factory's global parameters changed after they were read (someone else edited "
        "them). Nothing was changed: read them again and retry."
    ),
}


def _read(client, resource_group: str, factory_name: str) -> tuple[dict, str | None]:
    """Current global parameters as {name: {"type":..., "value":...}} and the resource's etag;
    ({}, None) if none exist yet. Writes pass the etag back, so a change made in between by
    someone else is never overwritten."""
    try:
        resource = client.global_parameters.get(resource_group, factory_name, _DEFAULT_RESOURCE_NAME)
    except ResourceNotFoundError:
        return {}, None
    wire = _to_wire_dict(resource)
    return (wire if isinstance(wire, dict) else {}), resource.etag


def _get_all_properties(client, resource_group: str, factory_name: str) -> dict:
    return _read(client, resource_group, factory_name)[0]


def _if_match(etag: str | None) -> dict:
    # No etag means the resource didn't exist when read: then it must still not exist.
    return {"If-Match": etag} if etag else {"If-None-Match": "*"}


def _write_all_properties(client, resource_group: str, factory_name: str, properties: dict, etag: str | None):
    """
    Writes the full properties dict back as the singleton "default" resource, only if it is
    unchanged since it was read (etag). Returns (error_dict, None) on validation failure or
    conflict, else (None, updated_resource).
    """
    error = _reject_if_dropped_fields({"properties": properties}, GlobalParameterResource, "global parameter")
    if error:
        return error, None
    resource = GlobalParameterResource.deserialize({"properties": properties})
    error = _reject_if_miscased(resource, "global parameter")
    if error:
        return error, None
    try:
        updated = client.global_parameters.create_or_update(
            resource_group, factory_name, _DEFAULT_RESOURCE_NAME, resource, headers=_if_match(etag)
        )
    except HttpResponseError as exc:
        if exc.status_code == 412:
            return dict(_CONFLICT), None
        raise
    return None, updated


def _delete_all(client, resource_group: str, factory_name: str, properties: dict, etag: str | None) -> dict | None:
    """Deletes the "default" resource (its last parameter is being removed) if unchanged.
    Nothing read means nothing to delete; a resource without an etag is never deleted."""
    if not properties:
        return None
    if not etag:
        return dict(_CONFLICT)
    try:
        client.global_parameters.delete(
            resource_group, factory_name, _DEFAULT_RESOURCE_NAME, headers={"If-Match": etag}
        )
    except HttpResponseError as exc:
        if exc.status_code == 412:
            return dict(_CONFLICT)
        raise
    return None


def list_global_parameters(
    factory_name: str,
    subscription_id: str,
    resource_group: str,
) -> dict:
    """
    Factory-wide global parameter sweep — name, type, and value for each. These are the
    factory-level parameters referenced by pipelines/datasets/linked services via
    @pipeline().globalParameters.<name>. Returns an empty list if the factory has no
    global parameters defined at all (there is no separate resource to create until the
    first one is added — see create_global_parameter).
    """
    client = _client(subscription_id)
    properties = _get_all_properties(client, resource_group, factory_name)
    return {
        "global_parameters": [
            {"name": name, "type": spec.get("type"), "value": spec.get("value")} for name, spec in properties.items()
        ]
    }


def get_global_parameter_definition_raw(
    global_parameter_name: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
) -> dict:
    """
    Full global parameter definition ({"type": ..., "value": ...}). Feed the returned dict
    back into update_global_parameter_definition (with edits applied) to apply a fix — e.g.
    a stale connection string or environment flag baked in as a global.
    """
    client = _client(subscription_id)
    properties = _get_all_properties(client, resource_group, factory_name)
    if global_parameter_name not in properties:
        return {"error": "global_parameter_not_found", "global_parameter_name": global_parameter_name}
    return properties[global_parameter_name]


class _GlobalParameter(Kind):
    """One key of the factory's single "default" resource: a write changes this key in the
    whole set and writes it back, only if no one changed the set since `read` saw it."""

    def read(self, client, resource_group: str, factory_name: str, name: str, seen: dict) -> dict | None:
        seen["properties"], seen["etag"] = _read(client, resource_group, factory_name)
        return seen["properties"].get(name)

    def write(self, client, resource_group: str, factory_name: str, name: str, seen: dict, definition: dict):
        merged = {**seen["properties"], name: definition}
        return _write_all_properties(client, resource_group, factory_name, merged, seen["etag"])

    def written(self, resource, name: str) -> dict | None:
        return _to_wire_dict(resource).get(name)

    def delete(self, client, resource_group: str, factory_name: str, name: str, seen: dict) -> dict | None:
        properties, etag = seen["properties"], seen["etag"]
        if remaining := {k: v for k, v in properties.items() if k != name}:
            return _write_all_properties(client, resource_group, factory_name, remaining, etag)[0]
        return _delete_all(client, resource_group, factory_name, properties, etag)


(
    create_global_parameter,
    update_global_parameter_definition,
    list_global_parameter_snapshots,
    rollback_global_parameter_definition,
    back_global_parameter_definition,
    forward_global_parameter_definition,
) = tools(_GlobalParameter("global parameter", "global_parameter_name", GlobalParameterResource))
