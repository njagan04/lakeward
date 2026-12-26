from mcp.types import Tool, ToolAnnotations

TOOLS = [
    Tool(
        name="list_data_flows",
        description="Factory-wide data flow sweep — name and type (e.g. MappingDataFlow) for each.",
        inputSchema={
            "type": "object",
            "properties": {},
            "required": [],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="create_data_flow",
        description='Create a new data flow; fails if the name exists (use update_data_flow_definition). `definition` is the shape get_data_flow_definition returns, or an ADF Studio/ARM export (its "properties" are used). Undo with rollback_definition to "before-creation".',
        inputSchema={
            "type": "object",
            "properties": {
                "data_flow_name": {"type": "string"},
                "definition": {
                    "type": "object",
                    "description": 'Data flow definition JSON — flat shape or {"name":..., "properties":{...}}.',
                },
                "reason": {
                    "type": "string",
                    "description": "Why this data flow is being created — shown to the user in the approval dialog.",
                },
                "state_name": {
                    "type": "string",
                    "description": 'Optional name for the created state. Defaults to "created" if omitted.',
                },
            },
            "required": ["data_flow_name", "definition", "reason"],
        },
        annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True
        ),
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
        description="Replace the data flow's full definition with `definition` (get_data_flow_definition's output with your edits; there is no partial patch). Snapshots the current state first; undo with back_definition.",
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
]
