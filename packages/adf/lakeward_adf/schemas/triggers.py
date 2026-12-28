from mcp.types import Tool, ToolAnnotations

from lakeward_adf.schemas._shared import run_list_arguments

TOOLS = [
    Tool(
        name="create_trigger",
        description='Create a new trigger; fails if the name exists (use update_trigger_definition). `definition` is the shape of the `definition` get_trigger returns. Undo with rollback_definition to "before-creation". Created Stopped: call start_trigger once verified.',
        inputSchema={
            "type": "object",
            "properties": {
                "trigger_name": {"type": "string"},
                "definition": {
                    "type": "object",
                    "description": "Trigger definition JSON — flat shape (type, typeProperties, pipelines, ...).",
                },
                "reason": {
                    "type": "string",
                    "description": "Why this trigger is being created — shown to the user in the approval dialog.",
                },
                "state_name": {
                    "type": "string",
                    "description": 'Optional name for the created state. Defaults to "created" if omitted.',
                },
            },
            "required": ["trigger_name", "definition", "reason"],
        },
        annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True
        ),
    ),
    Tool(
        name="get_trigger",
        description="A trigger's runtime state (Started/Stopped/Disabled) and its full `definition`: schedule or event settings and the pipelines it starts. Edit that for update_trigger_definition.",
        inputSchema={
            "type": "object",
            "properties": {
                "trigger_name": {"type": "string"},
            },
            "required": ["trigger_name"],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="update_trigger_definition",
        description="Replace the trigger's full definition with `definition` (the `definition` get_trigger returns, with your edits; there is no partial patch). Snapshots the current state first; undo with back_definition. Doesn't start or stop it (use start_trigger/stop_trigger).",
        inputSchema={
            "type": "object",
            "properties": {
                "trigger_name": {"type": "string"},
                "definition": {"type": "object", "description": "Modified trigger definition JSON."},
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
            "required": ["trigger_name", "definition", "reason", "change_summary"],
        },
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True),
    ),
    Tool(
        name="start_trigger",
        description="Starts a stopped or disabled trigger.",
        inputSchema={
            "type": "object",
            "properties": {
                "trigger_name": {"type": "string"},
                "reason": {
                    "type": "string",
                    "description": "Why this fix was chosen — shown to the user in the approval dialog.",
                },
            },
            "required": ["trigger_name", "reason"],
        },
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True),
    ),
    Tool(
        name="stop_trigger",
        description="Stops a running trigger. Inverse of start_trigger — use to pause a misfiring trigger.",
        inputSchema={
            "type": "object",
            "properties": {
                "trigger_name": {"type": "string"},
                "reason": {
                    "type": "string",
                    "description": "Why this fix was chosen — shown to the user in the approval dialog.",
                },
            },
            "required": ["trigger_name", "reason"],
        },
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True),
    ),
    Tool(
        name="list_triggers",
        description="Factory-wide trigger sweep — every trigger's name, type, and runtime state.",
        inputSchema={
            "type": "object",
            "properties": {},
            "required": [],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="get_trigger_run_history",
        description="Runs of one trigger (not of the pipelines it starts). Needed for tumbling-window and event triggers, where the trigger run itself can fail, be rerun or cancelled.",
        inputSchema={
            "type": "object",
            "properties": {
                "trigger_name": {"type": "string"},
                "days": {"type": "integer", "default": 7},
                **run_list_arguments("Succeeded", "Failed", "Inprogress"),
            },
            "required": ["trigger_name"],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="rerun_trigger_run",
        description=(
            "Reruns a specific trigger run. Needed for tumbling-window/event triggers that don't go "
            "through pipelines.create_run — rerun_pipeline cannot retry these."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "trigger_name": {"type": "string"},
                "trigger_run_id": {"type": "string"},
                "reason": {
                    "type": "string",
                    "description": "Why this fix was chosen — shown to the user in the approval dialog.",
                },
            },
            "required": ["trigger_name", "trigger_run_id", "reason"],
        },
        annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True
        ),
    ),
    Tool(
        name="cancel_trigger_run",
        description="Cancels a specific in-progress trigger run (tumbling-window/event triggers).",
        inputSchema={
            "type": "object",
            "properties": {
                "trigger_name": {"type": "string"},
                "trigger_run_id": {"type": "string"},
                "reason": {
                    "type": "string",
                    "description": "Why this run is being cancelled — shown in the approval dialog.",
                },
            },
            "required": ["trigger_name", "trigger_run_id", "reason"],
        },
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True),
    ),
]
