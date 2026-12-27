"""
The history tools every resource kind shares: create, update, list snapshots, rollback,
back, forward. One engine; each kind is a `Kind` naming its SDK model and tool argument.
"""

import functools
import threading

from lakeward_adf.tools._checkpoints import _ensure_baseline, _list_snapshots, _navigate, _push_snapshot, _snapshot_dir
from lakeward_adf.tools._shared import _client, _live, _reject_if_dropped_fields, _reject_if_miscased, _to_wire_dict


class Kind:
    """A resource kind ADF stores as one whole definition (pipeline, dataset, ...).
    Subclasses override `stored`, `check`, or read/write/delete where a kind differs.
    `seen` is one tool call's scratch dict: what `read` saw, for `write`/`delete` to build on."""

    def __init__(self, label: str, arg: str, model, *, wrapped: bool = True):
        self.label = label  # "data flow": messages
        self.arg = arg  # "data_flow_name": the tool argument naming it
        self.model = model  # DataFlowResource
        self.wrapped = wrapped  # deserialize {"properties": definition}, not the flat dict
        self.noun = label.replace(" ", "_")  # "data_flow": error codes; plus "s", the client's attribute
        self.key = label.replace(" ", "")  # "dataflow": the snapshot folder

    def stored(self, definition: dict | None) -> dict | None:
        """The definition as snapshots store and compare it."""
        return definition

    def check(self, definition: dict) -> dict | None:
        """An error dict if this definition must never be written."""
        return None

    def _ops(self, client):
        return getattr(client, self.noun + "s")

    def read(self, client, resource_group: str, factory_name: str, name: str, seen: dict) -> dict | None:
        return self.stored(_live(lambda: self._ops(client).get(resource_group, factory_name, name)))

    def write(self, client, resource_group: str, factory_name: str, name: str, seen: dict, definition: dict):
        """(error, None) if refused, else (None, the resource Azure returned)."""
        if error := self.check(definition):
            return error, None
        raw = {"properties": definition} if self.wrapped else definition
        if error := _reject_if_dropped_fields(raw, self.model, self.label):
            return error, None
        resource = self.model.deserialize(raw)
        if error := _reject_if_miscased(resource, self.label):
            return error, None
        return None, self._ops(client).create_or_update(resource_group, factory_name, name, resource)

    def written(self, resource, name: str) -> dict | None:
        """The stored definition of what `write` returned."""
        return self.stored(_to_wire_dict(resource))

    def delete(self, client, resource_group: str, factory_name: str, name: str, seen: dict) -> dict | None:
        self._ops(client).delete(resource_group, factory_name, name)
        return None


# ponytail: one lock per resource, inside this process. Two servers sharing a state folder can
# still interleave; that needs a lock file.
_LOCKS: dict[tuple[str, str, str], threading.Lock] = {}


def _one_at_a_time(change):
    """Changes to the same resource wait for each other. Each one reads Azure, writes Azure and
    then records history: interleaved, history would name the wrong version as the live one."""

    @functools.wraps(change)
    def locked(kind: Kind, name: str, factory_name: str, **args) -> dict:
        key = (kind.key, factory_name.lower(), name.lower())  # ADF names ignore case
        with _LOCKS.setdefault(key, threading.Lock()):
            return change(kind, name, factory_name, **args)

    return locked


def _unwrapped(definition: dict) -> dict:
    """An ADF Studio / ARM export wraps the definition in {"name": ..., "properties": {...}}."""
    return definition.get("properties", definition)


@_one_at_a_time
def create(
    kind: Kind,
    name: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
    definition: dict,
    reason: str,
    state_name: str | None = None,
) -> dict:
    target = (_client(subscription_id), resource_group, factory_name, name, {})
    if kind.read(*target) is not None:
        return {"error": f"{kind.noun}_already_exists", kind.arg: name}
    _snapshot_dir(kind.key, factory_name, name)  # a name history can't store is refused before Azure is touched
    error, created = kind.write(*target, _unwrapped(definition))
    if error:
        return error
    # Recorded only once the create succeeded, so a refused create leaves no history.
    _push_snapshot(
        kind.key,
        factory_name,
        name,
        definition=None,
        reason=reason,
        change_summary=f"{kind.label} did not exist",
        state_name="before-creation",
        action="create",
    )
    saved = _push_snapshot(
        kind.key,
        factory_name,
        name,
        definition=kind.written(created, name),
        reason=reason,
        change_summary=f"{kind.label} created",
        state_name=state_name or "created",
    )
    return {
        kind.arg: name,
        "created": True,
        "reason": reason,
        "saved_state_name": saved["state_name"],
        "etag": created.etag,
    }


@_one_at_a_time
def update(
    kind: Kind,
    name: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
    definition: dict,
    reason: str,
    change_summary: str,
    state_name: str | None = None,
) -> dict:
    target = (_client(subscription_id), resource_group, factory_name, name, {})
    current = kind.read(*target)
    if current is None:
        return {"error": f"{kind.noun}_not_found", kind.arg: name}
    _ensure_baseline(kind.key, factory_name, name, current, reason)
    error, updated = kind.write(*target, _unwrapped(definition))
    if error:
        return error
    saved = _push_snapshot(
        kind.key,
        factory_name,
        name,
        definition=kind.written(updated, name),
        reason=reason,
        change_summary=change_summary,
        state_name=state_name,
    )
    return {
        kind.arg: name,
        "updated": True,
        "reason": reason,
        "change_summary": change_summary,
        "saved_state_name": saved["state_name"],
        "etag": updated.etag,
    }


def snapshots(kind: Kind, name: str, factory_name: str, subscription_id: str, resource_group: str) -> dict:
    return {kind.arg: name, "states": _list_snapshots(kind.key, factory_name, name)}


@_one_at_a_time
def move(
    kind: Kind,
    name: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
    reason: str,
    confirm_delete: bool = False,
    state_name: str | None = None,
    direction: str | None = None,
) -> dict:
    """rollback (to `state_name`), back or forward (one step in `direction`)."""
    target = (_client(subscription_id), resource_group, factory_name, name, {})
    return _navigate(
        kind.key,
        factory_name,
        name,
        kind.arg,
        direction,
        reason,
        confirm_delete,
        delete_fn=lambda: kind.delete(*target),
        apply_fn=lambda definition: kind.write(*target, definition)[0],
        live_fn=lambda: kind.read(*target),
        state_name=state_name,
    )


def tools(kind: Kind) -> tuple:
    """The create and update tools of one kind, called with the tool's own arguments.
    The other history tools take the kind as an argument: see history.py."""

    def bind(fn):
        return lambda **args: fn(kind, args.pop(kind.arg), **args)

    return bind(create), bind(update)
