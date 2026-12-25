from mcp.types import Tool, ToolAnnotations

TOOLS = [
    Tool(
        name="list_pipelines",
        description="List all pipelines in the data factory.",
        inputSchema={
            "type": "object",
            "properties": {
            },
            "required": [],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="create_pipeline",
        description="Create a new pipeline; fails if the name exists (use update_pipeline_definition). `definition` is the shape get_pipeline_definition_raw returns, or an ADF Studio/ARM export (its \"properties\" are used). Undo with rollback_pipeline_definition to \"before-creation\".",
        inputSchema={
            "type": "object",
            "properties": {
                "pipeline_name": {"type": "string"},
                "definition": {
                    "type": "object",
                    "description": "Pipeline definition JSON — flat shape or {\"name\":..., \"properties\":{...}}.",
                },
                "reason": {
                    "type": "string",
                    "description": "Why this pipeline is being created — shown to the user in the approval dialog.",
                },
                "state_name": {
                    "type": "string",
                    "description": "Optional name for the created state. Defaults to \"created\" if omitted.",
                },
            },
            "required": ["pipeline_name", "definition", "reason"],
        },
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True),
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
        description="Every activity in one pipeline run: name, type, status, timing, activity_run_id. No input/output (use get_activity_run_io for one activity).",
        inputSchema={
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "days": {"type": "integer", "default": 30, "description": "How far back to search for the run."},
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
        description="Get current status of a specific pipeline run (used for freshness check before rerun).",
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
            },
            "required": ["pipeline_name"],
        },
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    Tool(
        name="list_pipeline_runs",
        description="Runs of every pipeline in the factory within a time window, like ADF Studio's Monitor tab. Use for factory-wide questions instead of get_pipeline_run_history per pipeline.",
        inputSchema={
            "type": "object",
            "properties": {
                "hours": {"type": "integer", "default": 24, "description": "How far back to search, in hours."},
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
        description="Trigger a new run of a pipeline.",
        inputSchema={
            "type": "object",
            "properties": {
                "pipeline_name": {"type": "string"},
                "parameters": {"type": "object"},
                "reason": {
                    "type": "string",
                    "description": "Why this rerun is being triggered — shown to the user in the approval dialog.",
                },
            },
            "required": ["pipeline_name", "reason"],
        },
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True),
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
        description="Replace the pipeline's full definition with `definition` (get_pipeline_definition_raw's output with your edits; there is no partial patch). Snapshots the current state first; undo with back_pipeline_definition.",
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
        name="list_pipeline_snapshots",
        description="Saved states of this pipeline (state_name, timestamp, reason, change_summary), oldest first. Use before rollback_pipeline_definition.",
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
        name="rollback_pipeline_definition",
        description="Restore a named state from list_pipeline_snapshots. Use back_/forward_pipeline_definition for one-step undo/redo. If the state predates the pipeline's creation, returns requires_confirmation (it would delete it): ask the human, then call again with confirm_delete=true.",
        inputSchema={
            "type": "object",
            "properties": {
                "pipeline_name": {"type": "string"},
                "reason": {
                    "type": "string",
                    "description": "Why the change is being reverted — shown in the approval dialog.",
                },
                "state_name": {
                    "type": "string",
                    "description": "Name of the state to jump to, from list_pipeline_snapshots.",
                },
                "confirm_delete": {
                    "type": "boolean",
                    "description": "Only set true after the human has explicitly agreed to delete the "
                                    "live pipeline, in response to a prior requires_confirmation result.",
                },
            },
            "required": ["pipeline_name", "reason", "state_name"],
        },
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=True),
    ),
    Tool(
        name="back_pipeline_definition",
        description="Undo: move the live pipeline one saved state back (history is kept). forward_pipeline_definition redoes. If that state predates the pipeline, returns requires_confirmation (it would delete it): ask the human, then call again with confirm_delete=true.",
        inputSchema={
            "type": "object",
            "properties": {
                "pipeline_name": {"type": "string"},
                "reason": {
                    "type": "string",
                    "description": "Why the change is being reverted — shown in the approval dialog.",
                },
                "confirm_delete": {
                    "type": "boolean",
                    "description": "Only set true after the human has explicitly agreed to delete the "
                                    "live pipeline, in response to a prior requires_confirmation result.",
                },
            },
            "required": ["pipeline_name", "reason"],
        },
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True),
    ),
    Tool(
        name="forward_pipeline_definition",
        description="Redo: move the live pipeline one saved state forward after back_pipeline_definition. Returns no_later_state_available at the newest state.",
        inputSchema={
            "type": "object",
            "properties": {
                "pipeline_name": {"type": "string"},
                "reason": {
                    "type": "string",
                    "description": "Why the change is being applied — shown in the approval dialog.",
                },
                "confirm_delete": {
                    "type": "boolean",
                    "description": "Only set true after the human has explicitly agreed to delete the "
                                    "live pipeline, in response to a prior requires_confirmation result.",
                },
            },
            "required": ["pipeline_name", "reason"],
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
