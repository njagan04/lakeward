from mcp.types import Tool, ToolAnnotations

TOOLS = [
    Tool(
        name="list_data_flows",
        description="Factory-wide data flow sweep — name and type (e.g. MappingDataFlow) for each.",
        inputSchema={
            "type": "object",
            "properties": {
            },
            "required": [],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="create_data_flow",
        description="Create a new data flow; fails if the name exists (use update_data_flow_definition). `definition` is the shape get_data_flow_definition returns, or an ADF Studio/ARM export (its \"properties\" are used). Undo with rollback_data_flow_definition to \"before-creation\".",
        inputSchema={
            "type": "object",
            "properties": {
                "data_flow_name": {"type": "string"},
                "definition": {
                    "type": "object",
                    "description": "Data flow definition JSON — flat shape or {\"name\":..., \"properties\":{...}}.",
                },
                "reason": {
                    "type": "string",
                    "description": "Why this data flow is being created — shown to the user in the approval dialog.",
                },
                "state_name": {
                    "type": "string",
                    "description": "Optional name for the created state. Defaults to \"created\" if omitted.",
                },
            },
            "required": ["data_flow_name", "definition", "reason"],
        },
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True),
    ),
    Tool(
        name="get_data_flow_definition",
        description="Full Mapping Data Flow definition: sources, sinks and transformation script. The only way to see inside a data flow; use for schema drift and logic failures, and as the input to update_data_flow_definition.",
        inputSchema={
            "type": "object",
            "properties": {
                "data_flow_name": {"type": "string"},
            },
            "required": ["data_flow_name"],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="update_data_flow_definition",
        description="Replace the data flow's full definition with `definition` (get_data_flow_definition's output with your edits; there is no partial patch). Snapshots the current state first; undo with back_data_flow_definition.",
        inputSchema={
            "type": "object",
            "properties": {
                "data_flow_name": {"type": "string"},
                "definition": {"type": "object", "description": "Modified output of get_data_flow_definition."},
                "reason": {
                    "type": "string",
                    "description": "The diagnosed root cause driving this change — shown in the approval dialog.",
                },
                "change_summary": {
                    "type": "string",
                    "description": "One-line human-readable diff of what changed.",
                },
                "state_name": {
                    "type": "string",
                    "description": "Optional name for the state being saved. Defaults to a slug of "
                                    "change_summary if omitted.",
                },
            },
            "required": ["data_flow_name", "definition", "reason", "change_summary"],
        },
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True),
    ),
    Tool(
        name="list_data_flow_snapshots",
        description="Lists every named state saved in this data flow's history, oldest first.",
        inputSchema={
            "type": "object",
            "properties": {
                "data_flow_name": {"type": "string"},
            },
            "required": ["data_flow_name"],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="rollback_data_flow_definition",
        description="Restore a named state from list_data_flow_snapshots. Use back_/forward_data_flow_definition for one-step undo/redo. If the state predates the data flow's creation, returns requires_confirmation (it would delete it): ask the human, then call again with confirm_delete=true.",
        inputSchema={
            "type": "object",
            "properties": {
                "data_flow_name": {"type": "string"},
                "reason": {
                    "type": "string",
                    "description": "Why the change is being reverted — shown in the approval dialog.",
                },
                "state_name": {
                    "type": "string",
                    "description": "Name of the state to jump to, from list_data_flow_snapshots.",
                },
                "confirm_delete": {
                    "type": "boolean",
                    "description": "Only set true after the human has explicitly agreed to delete the "
                                    "live data flow, in response to a prior requires_confirmation result.",
                },
            },
            "required": ["data_flow_name", "reason", "state_name"],
        },
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=True),
    ),
    Tool(
        name="back_data_flow_definition",
        description=(
            "Steps one checkpoint back through this data flow's history — see back_pipeline_definition for "
            "the full behavior."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "data_flow_name": {"type": "string"},
                "reason": {
                    "type": "string",
                    "description": "Why the change is being reverted — shown in the approval dialog.",
                },
                "confirm_delete": {
                    "type": "boolean",
                    "description": "Only set true after the human has explicitly agreed to delete the "
                                    "live data flow, in response to a prior requires_confirmation result.",
                },
            },
            "required": ["data_flow_name", "reason"],
        },
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True),
    ),
    Tool(
        name="forward_data_flow_definition",
        description=(
            "Steps one checkpoint forward through this data flow's history — see forward_pipeline_definition "
            "for the full behavior."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "data_flow_name": {"type": "string"},
                "reason": {
                    "type": "string",
                    "description": "Why the change is being applied — shown in the approval dialog.",
                },
                "confirm_delete": {
                    "type": "boolean",
                    "description": "Only set true after the human has explicitly agreed to delete the "
                                    "live data flow, in response to a prior requires_confirmation result.",
                },
            },
            "required": ["data_flow_name", "reason"],
        },
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True),
    ),
]
