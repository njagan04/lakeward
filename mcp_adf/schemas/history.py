from mcp.types import Tool, ToolAnnotations

_RESOURCE = {
    "resource_type": {
        "type": "string",
        "enum": ["pipeline", "trigger", "linked_service", "dataset", "data_flow", "global_parameter"],
    },
    "name": {"type": "string", "description": "Name of that pipeline, trigger, ..."},
}
_REASON = {"type": "string", "description": "Why, shown in the approval dialog."}
_CONFIRM_DELETE = {
    "type": "boolean",
    "description": "Only set true after the human has explicitly agreed to delete the live resource, "
    "in response to a prior requires_confirmation result.",
}
_MAY_DELETE = (
    "If that state predates the resource, returns requires_confirmation (it would delete it): "
    "ask the human, then call again with confirm_delete=true."
)

TOOLS = [
    Tool(
        name="list_snapshots",
        description="Saved states (versions, checkpoints) of one resource: state_name, timestamp, reason, change_summary, oldest first. Use before rollback_definition.",
        inputSchema={"type": "object", "properties": {**_RESOURCE}, "required": ["resource_type", "name"]},
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="rollback_definition",
        description=f"Restore a resource to a named state from list_snapshots. For one-step undo/redo use back_definition/forward_definition. {_MAY_DELETE}",
        inputSchema={
            "type": "object",
            "properties": {
                **_RESOURCE,
                "state_name": {"type": "string", "description": "State to move to, from list_snapshots."},
                "reason": _REASON,
                "confirm_delete": _CONFIRM_DELETE,
            },
            "required": ["resource_type", "name", "state_name", "reason"],
        },
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=True),
    ),
    Tool(
        name="back_definition",
        description=f"Undo the last change: move a live resource one saved state back (history is kept). forward_definition redoes. {_MAY_DELETE}",
        inputSchema={
            "type": "object",
            "properties": {**_RESOURCE, "reason": _REASON, "confirm_delete": _CONFIRM_DELETE},
            "required": ["resource_type", "name", "reason"],
        },
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True),
    ),
    Tool(
        name="forward_definition",
        description="Redo: move a live resource one saved state forward after back_definition. Returns no_later_state_available at the newest state.",
        inputSchema={
            "type": "object",
            "properties": {**_RESOURCE, "reason": _REASON, "confirm_delete": _CONFIRM_DELETE},
            "required": ["resource_type", "name", "reason"],
        },
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True),
    ),
]
