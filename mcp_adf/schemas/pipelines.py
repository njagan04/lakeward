from mcp.types import Tool, ToolAnnotations

from mcp_adf.schemas._shared import run_list_arguments

TOOLS = [
    Tool(
        name="list_pipelines",
        description="List all pipelines in the data factory.",
        inputSchema={
            "type": "object",
            "properties": {},
            "required": [],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="create_pipeline",
        description='Create a new pipeline; fails if the name exists (use update_pipeline_definition). `definition` is the shape get_pipeline_definition_raw returns, or an ADF Studio/ARM export (its "properties" are used). Undo with rollback_definition to "before-creation".',
        inputSchema={
            "type": "object",
            "properties": {
                "pipeline_name": {"type": "string"},
                "definition": {
                    "type": "object",
                    "description": 'Pipeline definition JSON — flat shape or {"name":..., "properties":{...}}.',
                },
                "reason": {
                    "type": "string",
                    "description": "Why this pipeline is being created — shown to the user in the approval dialog.",
                },
                "state_name": {
                    "type": "string",
                    "description": 'Optional name for the created state. Defaults to "created" if omitted.',
                },
            },
            "required": ["pipeline_name", "definition", "reason"],
        },
        annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True
        ),
    ),
    Tool(
        name="get_activity_run_error",
        description="Activity-level error detail for the failed run behind a failure event: the run that ended closest to event_timestamp. Follows ExecutePipeline chains to the failing activity.",
        inputSchema={
            "type": "object",
            "properties": {
                "pipeline_name": {"type": "string"},
                "event_timestamp": {"type": "string", "description": "ISO-8601 timestamp from the failure event"},
            },
            "required": ["pipeline_name", "event_timestamp"],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="list_activity_runs",
        description="Every activity in one pipeline run: name, type, status, timing, activity_run_id. reused_from_earlier_run marks steps a resumed run did not repeat. No input/output (use get_activity_run_io for one activity).",
        inputSchema={
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "days": {"type": "integer", "default": 30, "description": "How far back to search for the run."},
                **run_list_arguments("Queued", "InProgress", "Succeeded", "Failed", "Cancelled"),
            },
            "required": ["run_id"],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="get_activity_run_io",
        description="Resolved input and output of one activity run: the real query after parameter substitution, rows affected, a Lookup's returned data. activity_run_id and run_id come from get_activity_run_error or list_activity_runs.",
        inputSchema={
            "type": "object",
            "properties": {
                "activity_run_id": {"type": "string"},
                "run_id": {"type": "string", "description": "The parent pipeline run id."},
                "days": {"type": "integer", "default": 30, "description": "How far back to search for the run."},
            },
            "required": ["activity_run_id", "run_id"],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="get_pipeline_run_status",
        description="One pipeline run's current status, message and the parameters it ran with. Check it before a rerun.",
        inputSchema={
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
            },
            "required": ["run_id"],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="get_pipeline_run_history",
        description="Fetch recent run history for a pipeline.",
        inputSchema={
            "type": "object",
            "properties": {
                "pipeline_name": {"type": "string"},
                "days": {"type": "integer", "default": 7},
                **run_list_arguments("Queued", "InProgress", "Succeeded", "Failed", "Canceling", "Cancelled"),
            },
            "required": ["pipeline_name"],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="list_pipeline_runs",
        description="Runs of every pipeline in the factory within a time window, like ADF Studio's Monitor tab. Filter by status, e.g. Failed. Use for factory-wide questions instead of get_pipeline_run_history per pipeline.",
        inputSchema={
            "type": "object",
            "properties": {
                "hours": {"type": "integer", "default": 24, "description": "How far back to search, in hours."},
                **run_list_arguments("Queued", "InProgress", "Succeeded", "Failed", "Canceling", "Cancelled"),
            },
            "required": [],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="get_activity_run_history",
        description=(
            "Aggregated summary of which activities have failed in recent runs of a pipeline. "
            "Returns failure counts and last error code per activity — useful for spotting recurring failures."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "pipeline_name": {"type": "string"},
                "days": {"type": "integer", "default": 7},
            },
            "required": ["pipeline_name"],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="get_pipeline_definition",
        description="Pipeline activity graph only: names, types, ExecutePipeline references. For timeouts, queries or dataset/linked-service details use get_pipeline_definition_raw.",
        inputSchema={
            "type": "object",
            "properties": {
                "pipeline_name": {"type": "string"},
            },
            "required": ["pipeline_name"],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="rerun_pipeline",
        description="Run a pipeline again. To retry a failed run pass its run_id: the new run gets the same parameters (otherwise they fall back to defaults, e.g. the wrong date). With from_failed_activity it continues from the failed activity instead of repeating the steps that succeeded. Without run_id: a fresh run with `parameters`.",
        inputSchema={
            "type": "object",
            "properties": {
                "pipeline_name": {"type": "string"},
                "parameters": {
                    "type": "object",
                    "description": "For a fresh run. Not together with run_id.",
                },
                "run_id": {
                    "type": "string",
                    "description": "The run to repeat with its own parameters. For a nested failure, the top run "
                    "(get_activity_run_error's run_id).",
                },
                "from_failed_activity": {
                    "type": "boolean",
                    "default": False,
                    "description": "Continue run_id from where it failed.",
                },
                "reason": {
                    "type": "string",
                    "description": "Why this rerun is being triggered — shown to the user in the approval dialog.",
                },
            },
            "required": ["pipeline_name", "reason"],
        },
        annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True
        ),
    ),
    Tool(
        name="get_pipeline_definition_raw",
        description="Full pipeline JSON: every activity's typeProperties (queries, dataset/linked-service refs), policy (timeout, retry) and dependsOn. Use during diagnosis to see why the failing activity failed, and as the input to update_pipeline_definition.",
        inputSchema={
            "type": "object",
            "properties": {
                "pipeline_name": {"type": "string"},
            },
            "required": ["pipeline_name"],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="update_pipeline_definition",
        description="Replace the pipeline's full definition with `definition` (get_pipeline_definition_raw's output with your edits; there is no partial patch). Snapshots the current state first; undo with back_definition.",
        inputSchema={
            "type": "object",
            "properties": {
                "pipeline_name": {"type": "string"},
                "definition": {"type": "object", "description": "Modified output of get_pipeline_definition_raw."},
                "reason": {
                    "type": "string",
                    "description": "The diagnosed root cause driving this change — shown in the approval dialog.",
                },
                "change_summary": {
                    "type": "string",
                    "description": "One-line human-readable diff, e.g. 'insert Wait(60s) between CopyBronze and CopySilver'.",
                },
                "state_name": {
                    "type": "string",
                    "description": "Optional name for the state being saved (what the pipeline looked like before "
                    "this change). Defaults to a slug of change_summary if omitted.",
                },
            },
            "required": ["pipeline_name", "definition", "reason", "change_summary"],
        },
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True),
    ),
    Tool(
        name="cancel_pipeline_run",
        description=(
            "Cancels a running (or hung) pipeline run. Call this before retrying a fix if a prior "
            "rerun_pipeline call is stuck rather than cleanly failed."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "reason": {
                    "type": "string",
                    "description": "Why this run is being cancelled — shown in the approval dialog.",
                },
            },
            "required": ["run_id", "reason"],
        },
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True),
    ),
]
