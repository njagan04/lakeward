from azure.mgmt.datafactory.models import LinkedServiceResource

from mcp_adf.tools._shared import _client, _to_wire_dict
from mcp_adf.tools._versioned import Kind, tools


def _masked_secrets(value, path: str = "") -> list[str]:
    """Paths of SecureString values that are ADF's mask ("**********"), not a real secret.
    ADF never returns secrets, so a definition read back from Azure (or stored in a snapshot)
    holds the mask; writing it would replace the real secret with the asterisks."""
    if isinstance(value, dict):
        if value.get("type") == "SecureString" and set(str(value.get("value", ""))) == {"*"}:
            return [path or "."]
        return [p for k, v in value.items() for p in _masked_secrets(v, f"{path}.{k}" if path else k)]
    if isinstance(value, list):
        return [p for i, v in enumerate(value) for p in _masked_secrets(v, f"{path}[{i}]")]
    return []


class _LinkedService(Kind):
    def check(self, definition: dict) -> dict | None:
        """Every write path (create, update, rollback, back/forward) refuses ADF's secret mask."""
        if masked := _masked_secrets(definition):
            return {
                "error": "masked_secret",
                "fields": masked,
                "message": (
                    "These secrets are ADF's mask ('**********'), not the real values: writing them "
                    "would replace the real secrets. Nothing was changed. Put the real secret in "
                    "these fields, or use an Azure Key Vault reference instead of a SecureString."
                ),
            }
        return None


(
    create_linked_service,
    update_linked_service_definition,
    list_linked_service_snapshots,
    rollback_linked_service_definition,
    back_linked_service_definition,
    forward_linked_service_definition,
) = tools(_LinkedService("linked service", "service_name", LinkedServiceResource))


def get_linked_service(
    service_name: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
) -> dict:
    """
    Evidence loop — name and type only (e.g. "AzureSqlDatabase"). Does NOT include the
    actual configured host/port/connection string — those live in typeProperties, which
    this deliberately lightweight tool omits. Use get_linked_service_definition_raw for
    the real connection details (needed for `network`/`config` diagnosis), or to get an
    editable structure for update_linked_service_definition.
    """
    client = _client(subscription_id)
    svc = client.linked_services.get(resource_group, factory_name, service_name)
    if svc is None:
        return {"name": service_name, "type": "unknown"}
    return {"name": svc.name, "type": svc.properties.type if svc.properties else "unknown"}


def list_linked_services(
    factory_name: str,
    subscription_id: str,
    resource_group: str,
) -> dict:
    """
    Factory-wide linked-service sweep, vs. get_linked_service's single lookup. Useful when
    the failing linked service isn't known by name up front (e.g. a `network` or
    `credential_expired` error only names a dataset or activity, not the linked service).
    """
    client = _client(subscription_id)
    services = client.linked_services.list_by_factory(resource_group, factory_name)
    return {
        "linked_services": [
            {"name": s.name, "type": s.properties.type if s.properties else "unknown"} for s in services
        ]
    }


def get_linked_service_definition_raw(
    service_name: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
) -> dict:
    """
    Full linked-service definition — the actual configured host/port/connection string
    live in typeProperties (e.g. AzureSqlDatabase's typeProperties.connectionString), which
    get_linked_service deliberately omits. Use this during diagnosis of `network`/`config`
    failures to see the real configured server address, and as the editable structure to
    feed back into update_linked_service_definition (with edits applied) to apply a fix.
    """
    client = _client(subscription_id)
    svc = client.linked_services.get(resource_group, factory_name, service_name)
    return _to_wire_dict(svc)
