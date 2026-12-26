from mcp.types import Tool, ToolAnnotations

TOOLS = [
    Tool(
        name="create_linked_service",
        description='Create a new linked service; fails if the name exists (use update_linked_service_definition). `definition` is the shape get_linked_service_definition_raw returns. Undo with rollback_definition to "before-creation".',
        inputSchema={
            "type": "object",
            "properties": {
                "service_name": {"type": "string"},
                "definition": {
                    "type": "object",
                    "description": "Linked service definition JSON — flat shape (type, typeProperties, ...).",
                },
                "reason": {
                    "type": "string",
                    "description": "Why this linked service is being created — shown to the user in the approval dialog.",
                },
                "state_name": {
                    "type": "string",
                    "description": 'Optional name for the created state. Defaults to "created" if omitted.',
                },
            },
            "required": ["service_name", "definition", "reason"],
        },
        annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True
        ),
    ),
    Tool(
        name="get_linked_service",
        description=(
            'Name and type only (e.g. "AzureSqlDatabase") — does NOT include the actual '
            "configured host/port/connection string. Use get_linked_service_definition_raw "
            "for the real connection details."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "service_name": {"type": "string"},
            },
            "required": ["service_name"],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="list_linked_services",
        description=(
            "Factory-wide linked-service sweep, vs. get_linked_service's single lookup. Useful when "
            "the failing linked service isn't known by name up front."
        ),
        inputSchema={
            "type": "object",
            "properties": {},
            "required": [],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="get_linked_service_definition_raw",
        description="Full linked-service definition, including the configured host, port and connection settings in typeProperties (secrets come back masked). Use to diagnose network/config failures, and as the input to update_linked_service_definition.",
        inputSchema={
            "type": "object",
            "properties": {
                "service_name": {"type": "string"},
            },
            "required": ["service_name"],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="update_linked_service_definition",
        description="Replace the linked service's full definition with `definition` (get_linked_service_definition_raw's output with your edits; there is no partial patch). Snapshots the current state first; undo with back_definition.",
        inputSchema={
            "type": "object",
            "properties": {
                "service_name": {"type": "string"},
                "definition": {
                    "type": "object",
                    "description": "Modified output of get_linked_service_definition_raw.",
                },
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
            "required": ["service_name", "definition", "reason", "change_summary"],
        },
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True),
    ),
]
