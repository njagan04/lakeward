"""Undo, redo, rollback and saved states: one tool each, for every resource type with history."""

from lakeward_adf.tools import data_flows, datasets, global_parameters, linked_services, pipelines, triggers
from lakeward_adf.tools._versioned import move, snapshots

_KINDS = {m.KIND.noun: m.KIND for m in (pipelines, triggers, linked_services, datasets, data_flows, global_parameters)}


def list_snapshots(resource_type: str, name: str, **target) -> dict:
    return snapshots(_KINDS[resource_type], name, **target)


def rollback_definition(resource_type: str, name: str, **args) -> dict:
    return move(_KINDS[resource_type], name, **args)


def back_definition(resource_type: str, name: str, **args) -> dict:
    return move(_KINDS[resource_type], name, direction="back", **args)


def forward_definition(resource_type: str, name: str, **args) -> dict:
    return move(_KINDS[resource_type], name, direction="forward", **args)
