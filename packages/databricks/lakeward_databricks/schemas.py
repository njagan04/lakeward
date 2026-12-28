"""The tools as a client sees them. Each is implemented by the function of the same name in tools/."""

from mcp.types import Tool, ToolAnnotations

_WORKSPACE = {"workspace": {"type": "string", "description": "From list_workspaces; the default one if left out."}}
# Text, not numbers: ids are longer than some clients can hold exactly in a number.
_ID = {"type": "string", "pattern": "^[0-9]+$"}
_JOB = {"job_id": {**_ID, "description": "From list_jobs."}}
_RUN = {"run_id": {**_ID, "description": "From list_job_runs."}}
_CLUSTER_ID = {"type": "string", "pattern": "^[A-Za-z0-9-]+$"}
_CLUSTER = {"cluster_id": {**_CLUSTER_ID, "description": "From list_clusters."}}
_RESOURCE = {
    "resource_type": {"type": "string", "enum": ["job", "cluster"]},
    "id": {**_CLUSTER_ID, "description": "The job_id or cluster_id."},
}
_REASON = {"reason": {"type": "string", "description": "Why, shown in the approval dialog."}}
_STATE_NAME = {"state_name": {"type": "string", "description": "Optional name for the saved state."}}
_CONFIRM = {
    "confirm_delete": {
        "type": "boolean",
        "description": "Only true after the human has explicitly agreed to delete the live job, in response to a "
        "prior requires_confirmation result.",
    }
}
_CONFIRM_RESTART = {
    "confirm_restart": {
        "type": "boolean",
        "description": "Only true after the human has explicitly agreed to restart the running cluster, in response "
        "to a prior requires_confirmation result.",
    }
}
_LIMIT = {
    "limit": {
        "type": "integer",
        "default": 100,
        "minimum": 1,
        "maximum": 1000,
        "description": "`more` in the answer says when there are more.",
    }
}
_MAY_DELETE = (
    "If it would delete the job (it did not exist in that state) or restart a running cluster, returns "
    "requires_confirmation: ask the human, then call again with confirm_delete=true or confirm_restart=true."
)
_RECREATES = "A deleted job is created again under a new job_id."


def _tool(name: str, description: str, properties: dict, required: tuple[str, ...] = (), **hints) -> Tool:
    """Reads by default; a tool that changes something says so in `hints` and requires a reason."""
    reads = not hints
    if not reads:
        properties, required = {**properties, **_REASON}, (*required, "reason")
        hints = {"destructiveHint": True, "idempotentHint": False, **hints}
    return Tool(
        name=name,
        description=description,
        inputSchema={"type": "object", "properties": {**_WORKSPACE, **properties}, "required": list(required)},
        annotations=ToolAnnotations(readOnlyHint=reads, openWorldHint=True, **hints),
    )


TOOLS = [
    Tool(
        name="list_workspaces",
        description="Every Databricks workspace the user has a login for: name, host and which is the default. Start here when no workspace is named.",
        inputSchema={"type": "object", "properties": {}},
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    ),
    _tool("whoami", "The Databricks user or service principal the calls run as.", {}),
    _tool(
        "list_jobs",
        "Jobs of the workspace: job_id, name, creator, schedule and whether it is paused.",
        {"name": {"type": "string", "description": "Only jobs with exactly this name (case-insensitive)."}, **_LIMIT},
    ),
    _tool(
        "get_job_definition",
        "A job's full `definition` (tasks, clusters, parameters, schedule), who it runs as, and whether a bundle manages it. Edit the definition for update_job_definition.",
        _JOB,
        ("job_id",),
    ),
    _tool(
        "list_job_runs",
        "Recent runs, newest first, of one job or the whole workspace, optionally with one result ('failed in the last 24 hours').",
        {
            "job_id": {**_ID, "description": "Only this job's runs."},
            "hours": {
                "type": "number",
                "exclusiveMinimum": 0,
                "description": "How far back to look; 24 if left out, no limit for RUNNING.",
            },
            "status": {
                "type": "string",
                "enum": ["RUNNING", "SUCCESS", "FAILED", "TIMEDOUT", "CANCELED", "SUCCESS_WITH_FAILURES"],
            },
            **_LIMIT,
        },
    ),
    _tool(
        "get_run",
        "One run: result, parameters, times, and each task's result and run_id (its last attempt).",
        _RUN,
        ("run_id",),
    ),
    _tool(
        "get_run_error",
        "Why a run failed: the error, trace and logs of every task that failed by itself, followed into jobs started by jobs and into loops. Usually the start of a diagnosis. Give a run_id, or a job_id for its last failed run (cancelled and skipped ones not counted).",
        {**_RUN, "job_id": {**_ID, "description": "Instead of run_id."}},
    ),
    _tool(
        "create_job",
        "Create a job; fails if one with its name exists (use update_job_definition). `definition` is the shape get_job_definition returns. Undo with back_definition. A schedule in it is active at once unless its pause_status is PAUSED.",
        {
            "definition": {
                "type": "object",
                "description": "Job settings JSON, with a name and tasks. `deployment` (from a bundle's job) is left out.",
            },
            **_STATE_NAME,
        },
        ("definition",),
        destructiveHint=False,
    ),
    _tool(
        "update_job_definition",
        "Replace a job's whole definition with `definition` (the one get_job_definition returns, with your edits; there is no partial patch). Saves the current state first; undo with back_definition. The answer lists what was removed and what Databricks did not store as sent.",
        {
            **_JOB,
            "definition": {"type": "object", "description": "The whole edited definition."},
            "change_summary": {"type": "string", "description": "One line: what changed."},
            **_STATE_NAME,
        },
        ("job_id", "definition", "change_summary"),
        idempotentHint=False,
    ),
    _tool(
        "delete_job",
        "Delete a job, after a requires_confirmation answer and the human's explicit yes. back_definition creates it again, but with a new id and without its runs and permissions.",
        {**_JOB, **_CONFIRM},
        ("job_id",),
        idempotentHint=False,
    ),
    _tool(
        "run_job",
        "Start a run of a job now. To retry a failed run use repair_run: it keeps the parameters and what already succeeded.",
        {
            **_JOB,
            "parameters": {
                "type": "object",
                "description": "Job parameters, name to value; the rest keep their defaults.",
                "additionalProperties": {"type": "string"},
            },
        },
        ("job_id",),
        idempotentHint=False,
    ),
    _tool("cancel_run", "Cancel a run that is running or waiting.", _RUN, ("run_id",), idempotentHint=True),
    _tool(
        "repair_run",
        "Run the failed tasks of a finished run again, and the tasks that depend on them, with the job as it is defined now. Tasks that succeeded are kept. Refused if tasks or their dependencies changed since the run: then use run_job with the parameters get_run shows. A run started by another job's task is repaired through the run that started it.",
        _RUN,
        ("run_id",),
        idempotentHint=False,
    ),
    _tool(
        "list_clusters",
        "All-purpose clusters: cluster_id, name, state, Spark version, node type, workers, idle minutes until they stop, creator. Not the clusters jobs make for themselves: those are in the job's definition.",
        _LIMIT,
    ),
    _tool(
        "get_cluster_definition",
        "A cluster's state, why it stopped, and its full `definition` (Spark version, node types, size, Spark settings). Edit the definition for update_cluster_definition.",
        _CLUSTER,
        ("cluster_id",),
    ),
    _tool(
        "get_cluster_events",
        "What happened to a cluster, newest first: starts, stops and their reason, resizes, lost nodes, failed init scripts, driver problems. Use when a cluster stops, doesn't start or is slow.",
        {**_CLUSTER, "limit": {**_LIMIT["limit"], "default": 50, "maximum": 500}},
        ("cluster_id",),
    ),
    _tool(
        "start_cluster",
        "Start a terminated cluster. It costs money while it runs: the answer says after how many idle minutes it stops by itself.",
        _CLUSTER,
        ("cluster_id",),
        destructiveHint=False,
    ),
    _tool(
        "restart_cluster",
        "Restart a running cluster. Everything that runs on it now is stopped, other people's work too.",
        _CLUSTER,
        ("cluster_id",),
        idempotentHint=False,
    ),
    _tool(
        "terminate_cluster",
        "Stop a cluster. Everything that runs on it now is stopped, other people's work too. The cluster and its definition stay; start_cluster starts it again.",
        _CLUSTER,
        ("cluster_id",),
        idempotentHint=True,
    ),
    _tool(
        "update_cluster_definition",
        "Replace a cluster's whole definition with `definition` (the one get_cluster_definition returns, with your edits; there is no partial patch). Saves the current state first; undo with back_definition. Set either num_workers or autoscale, not both. A terminated cluster stays terminated. A running one is restarted: returns requires_confirmation first; ask the human, then call again with confirm_restart=true.",
        {
            **_CLUSTER,
            "definition": {"type": "object", "description": "The whole edited definition."},
            "change_summary": {"type": "string", "description": "One line: what changed."},
            **_STATE_NAME,
            **_CONFIRM_RESTART,
        },
        ("cluster_id", "definition", "change_summary"),
        idempotentHint=False,
    ),
    _tool(
        "list_snapshots",
        "Saved states (versions, checkpoints) of a job or cluster: state_name, timestamp, reason, change_summary, oldest first. Use before rollback_definition.",
        _RESOURCE,
        ("resource_type", "id"),
    ),
    _tool(
        "back_definition",
        f"Undo the last change: move a job or cluster one saved state back (history is kept). forward_definition redoes. {_RECREATES} {_MAY_DELETE}",
        {**_RESOURCE, **_CONFIRM, **_CONFIRM_RESTART},
        ("resource_type", "id"),
        idempotentHint=False,
    ),
    _tool(
        "forward_definition",
        f"Redo: move a job or cluster one saved state forward after back_definition. {_RECREATES} {_MAY_DELETE}",
        {**_RESOURCE, **_CONFIRM, **_CONFIRM_RESTART},
        ("resource_type", "id"),
        idempotentHint=False,
    ),
    _tool(
        "rollback_definition",
        f"Restore a job or cluster to a named state from list_snapshots. For one step use back_definition or forward_definition. {_RECREATES} {_MAY_DELETE}",
        {
            **_RESOURCE,
            "state_name": {"type": "string", "description": "State to move to, from list_snapshots."},
            **_CONFIRM,
            **_CONFIRM_RESTART,
        },
        ("resource_type", "id", "state_name"),
        idempotentHint=True,
    ),
]
