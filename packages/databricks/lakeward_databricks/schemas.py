"""The tools as a client sees them. Each is implemented by the function of the same name in tools/."""

from mcp.types import Tool, ToolAnnotations

_WORKSPACE = {"workspace": {"type": "string", "description": "From list_workspaces; the default one if left out."}}
# Text, not numbers: ids are longer than some clients can hold exactly in a number.
_ID = {"type": "string", "pattern": "^[0-9]+$"}
_JOB = {"job_id": {**_ID, "description": "From list_jobs."}}
_RUN = {"run_id": {**_ID, "description": "From list_job_runs."}}
_REASON = {"reason": {"type": "string", "description": "Why, shown in the approval dialog."}}
_LIMIT = {
    "limit": {
        "type": "integer",
        "default": 100,
        "minimum": 1,
        "maximum": 1000,
        "description": "`more` in the answer says when there are more.",
    }
}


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
        "A job's full `definition` (tasks, clusters, parameters, schedule), who it runs as, and whether a bundle manages it.",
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
]
