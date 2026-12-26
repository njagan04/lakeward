from mcp.types import Tool, ToolAnnotations

TOOLS = [
    Tool(
        name="create_dataset",
        description='Create a new dataset; fails if the name exists (use update_dataset_definition). `definition` is the shape get_dataset_definition_raw returns, or an ADF Studio/ARM export (its "properties" are used). Undo with rollback_definition to "before-creation".',
        inputSchema={
            "type": "object",
            "properties": {
                "dataset_name": {"type": "string"},
                "definition": {
                    "type": "object",
                    "description": 'Dataset definition JSON — flat shape or {"name":..., "properties":{...}}.',
                },
                "reason": {
                    "type": "string",
                    "description": "Why this dataset is being created — shown to the user in the approval dialog.",
                },
                "state_name": {
                    "type": "string",
                    "description": 'Optional name for the created state. Defaults to "created" if omitted.',
                },
            },
            "required": ["dataset_name", "definition", "reason"],
        },
        annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True
        ),
    ),
    Tool(
        name="list_datasets",
        description="Factory-wide dataset sweep — name, type, and backing linked service for each.",
        inputSchema={
            "type": "object",
            "properties": {},
            "required": [],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="get_dataset_definition_raw",
        description="Full dataset definition: schema, structure, linked-service reference, parameters. Evidence for schema drift, and the input to update_dataset_definition.",
        inputSchema={
            "type": "object",
            "properties": {
                "dataset_name": {"type": "string"},
            },
            "required": ["dataset_name"],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="update_dataset_definition",
        description="Replace the dataset's full definition with `definition` (get_dataset_definition_raw's output with your edits; there is no partial patch). Snapshots the current state first; undo with back_definition.",
        inputSchema={
            "type": "object",
            "properties": {
                "dataset_name": {"type": "string"},
                "definition": {"type": "object", "description": "Modified output of get_dataset_definition_raw."},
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
            "required": ["dataset_name", "definition", "reason", "change_summary"],
        },
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True),
    ),
]
