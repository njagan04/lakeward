from mcp.types import Tool, ToolAnnotations

TOOLS = [
    Tool(
        name="create_global_parameter",
        description='Create a new global parameter; fails if the name exists (use update_global_parameter_definition). `definition` is the shape get_global_parameter_definition_raw returns. Undo with rollback_definition to "before-creation".',
        inputSchema={
            "type": "object",
            "properties": {
                "global_parameter_name": {"type": "string"},
                "definition": {
                    "type": "object",
                    "description": 'e.g. {"type": "String", "value": "..."}.',
                },
                "reason": {
                    "type": "string",
                    "description": "Why this global parameter is being created — shown in the approval dialog.",
                },
                "state_name": {
                    "type": "string",
                    "description": 'Optional name for the created state. Defaults to "created" if omitted.',
                },
            },
            "required": ["global_parameter_name", "definition", "reason"],
        },
        annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True
        ),
    ),
    Tool(
        name="list_global_parameters",
        description=(
            "Factory-wide global parameter sweep — name, type, and value for each. These are the "
            "factory-level parameters referenced by pipelines/datasets/linked services via "
            "@pipeline().globalParameters.<name>."
        ),
        inputSchema={
            "type": "object",
            "properties": {},
            "required": [],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="get_global_parameter_definition_raw",
        description=(
            'Full global parameter definition ({"type": ..., "value": ...}). Feed the returned dict back '
            "into update_global_parameter_definition (with edits applied) to apply a fix."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "global_parameter_name": {"type": "string"},
            },
            "required": ["global_parameter_name"],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="update_global_parameter_definition",
        description="Replace a global parameter's type and value with `definition` (get_global_parameter_definition_raw's output with edits). Snapshots the current state first; undo with back_definition.",
        inputSchema={
            "type": "object",
            "properties": {
                "global_parameter_name": {"type": "string"},
                "definition": {
                    "type": "object",
                    "description": "Modified output of get_global_parameter_definition_raw, e.g. "
                    '{"type": "String", "value": "..."}.',
                },
                "reason": {
                    "type": "string",
                    "description": "The diagnosed root cause driving this change — shown in the approval dialog.",
                },
                "change_summary": {
                    "type": "string",
                    "description": "One-line human-readable diff, e.g. 'point ApiBaseUrl at the new prod endpoint'.",
                },
                "state_name": {
                    "type": "string",
                    "description": "Optional name for the state being saved (what the parameter looked like "
                    "before this change). Defaults to a slug of change_summary if omitted.",
                },
            },
            "required": ["global_parameter_name", "definition", "reason", "change_summary"],
        },
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True),
    ),
]
