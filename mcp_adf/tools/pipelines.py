from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

from azure.mgmt.datafactory import DataFactoryManagementClient
from azure.mgmt.datafactory.models import PipelineResource, RunFilterParameters, RunQueryFilter

from mcp_adf.tools._shared import _all_runs, _client, _listed, _recent, _to_wire_dict
from mcp_adf.tools._versioned import Kind, tools

# Runs queried at once: fits the 10 connections the client keeps open, and stays gentle on ADF's
# per-subscription query limit (the SDK waits and retries when throttled).
_WORKERS = 8

# Pipelines deserialize from the flat definition: wrapped in "properties", the SDK drops
# each activity's "type".
KIND = Kind("pipeline", "pipeline_name", PipelineResource, wrapped=False)
create_pipeline, update_pipeline_definition = tools(KIND)


def list_pipelines(
    factory_name: str,
    subscription_id: str,
    resource_group: str,
) -> dict:
    """List all pipeline names in the data factory."""
    client = _client(subscription_id)
    pipelines = client.pipelines.list_by_factory(resource_group, factory_name)
    return {"pipelines": [p.name for p in pipelines]}


def _get_failed_activities_for_run(
    client: DataFactoryManagementClient,
    resource_group: str,
    factory_name: str,
    run_id: str,
    window_start: datetime,
    window_end: datetime,
) -> list:
    """Fetch failed activity runs for a known run_id."""
    activity_filter = RunFilterParameters(
        last_updated_after=window_start,
        last_updated_before=window_end,
    )
    activities = _all_runs(
        lambda p: client.activity_runs.query_by_pipeline_run(resource_group, factory_name, run_id, p),
        activity_filter,
        "ActivityRunStart",
    )
    return [a for a in activities if a.status == "Failed"]


def _follow_single_chain(
    client: DataFactoryManagementClient,
    resource_group: str,
    factory_name: str,
    root_step: dict,
    window_start: datetime,
    window_end: datetime,
    max_depth: int,
) -> dict:
    """Follow one ExecutePipeline chain from a known starting step to its leaf failure."""
    execution_path = [root_step]
    current_run_id = root_step.pop("_child_run_id", None)
    current_pipeline = root_step.pop("_child_pipeline", "unknown")

    if not current_run_id:
        return {"execution_path": execution_path, "leaf": _make_leaf(root_step)}

    for _ in range(max_depth):
        failed = _get_failed_activities_for_run(
            client, resource_group, factory_name, current_run_id, window_start, window_end
        )
        if not failed:
            break
        activity = failed[0]
        step = {
            "pipeline_name": current_pipeline,
            "run_id": current_run_id,
            "activity_name": activity.activity_name,
            "activity_type": activity.activity_type,
            "activity_run_id": activity.activity_run_id,
            "error": activity.error,
        }
        execution_path.append(step)
        if activity.activity_type != "ExecutePipeline":
            break
        child_output = activity.output or {}
        child_run_id = child_output.get("pipelineRunId")
        child_pipeline = child_output.get("pipelineName", "unknown")
        if not child_run_id:
            break
        current_run_id = child_run_id
        current_pipeline = child_pipeline

    leaf_step = execution_path[-1]
    return {"execution_path": execution_path, "leaf": _make_leaf(leaf_step)}


def _err_field(err, key: str, attr: str) -> str | None:
    """A field of an activity error, which ADF returns as a dict or as an SDK object."""
    return err.get(key) if isinstance(err, dict) else getattr(err, attr, None)


def _make_leaf(step: dict) -> dict:
    err = step.get("error") or {}
    return {
        "pipeline_name": step["pipeline_name"],
        "run_id": step["run_id"],
        "activity_name": step["activity_name"],
        "activity_type": step["activity_type"],
        "activity_run_id": step.get("activity_run_id"),
        "error_code": _err_field(err, "errorCode", "error_code"),
        "failure_type": _err_field(err, "failureType", "failure_type"),
        "error_source": _err_field(err, "target", "target"),
        "message": _err_field(err, "message", "message"),
    }


def _resolve_nested_failure(
    client: DataFactoryManagementClient,
    resource_group: str,
    factory_name: str,
    run_id: str,
    pipeline_name: str,
    window_start: datetime,
    window_end: datetime,
    max_depth: int = 5,
) -> dict:
    """
    Resolve ALL failed activity branches from a given run_id. Handles parallel activity
    failures by following each failed branch independently (fan-out support).

    Returns:
      - execution_path / depth / leaf  → primary branch (first failed activity)
      - failed_branches                → list of {execution_path, leaf} for every failed branch
    """
    failed_activities = _get_failed_activities_for_run(
        client, resource_group, factory_name, run_id, window_start, window_end
    )
    if not failed_activities:
        return {"run_id": run_id, "execution_path": [], "leaf": None, "failed_branches": []}

    def follow(activity) -> dict:
        step = {
            "pipeline_name": pipeline_name,
            "run_id": run_id,
            "activity_name": activity.activity_name,
            "activity_type": activity.activity_type,
            "activity_run_id": activity.activity_run_id,
            "error": activity.error,
        }
        if activity.activity_type == "ExecutePipeline":
            output = activity.output or {}
            child_run_id = output.get("pipelineRunId")
            child_pipeline = output.get("pipelineName", "unknown")
            step["_child_run_id"] = child_run_id
            step["_child_pipeline"] = child_pipeline
            branch = _follow_single_chain(
                client,
                resource_group,
                factory_name,
                step,
                window_start,
                window_end,
                max_depth - 1,
            )
        else:
            branch = {"execution_path": [step], "leaf": _make_leaf(step)}
        branch["depth"] = len(branch["execution_path"])
        return branch

    with ThreadPoolExecutor(_WORKERS) as pool:
        branches = list(pool.map(follow, failed_activities))
    primary = branches[0]
    return {
        "run_id": run_id,
        "execution_path": primary["execution_path"],
        "depth": primary["depth"],
        "leaf": primary["leaf"],
        "failed_branches": branches,
    }


def _to_utc(timestamp: str) -> datetime:
    """ISO timestamp as UTC: an offset (+05:30, Z) is converted; no offset means UTC."""
    ts = datetime.fromisoformat(timestamp)
    return ts.astimezone(UTC) if ts.tzinfo else ts.replace(tzinfo=UTC)


def _as_utc(moment: datetime | None) -> datetime | None:
    return moment.replace(tzinfo=UTC) if moment is not None and moment.tzinfo is None else moment


def _run_at(failed_runs: list, ts: datetime):
    """
    The failed run behind a failure event at `ts`. A failed run ends when it fails, so it's the
    run whose end is closest to the event (on a tie, the one that ended first). Runs without an
    end time fall back to the latest one that started at or before the event, then to the
    newest. An automatic retry that starts after the event is never mistaken for the failure.
    """
    ended = [r for r in failed_runs if r.run_end is not None]
    if ended:
        return min(ended, key=lambda r: (abs(_as_utc(r.run_end) - ts), _as_utc(r.run_end) > ts))
    started = [r for r in failed_runs if r.run_start is not None and _as_utc(r.run_start) <= ts]
    if started:
        return max(started, key=lambda r: _as_utc(r.run_start))
    return failed_runs[0]


def get_activity_run_error(
    pipeline_name: str,
    factory_name: str,
    event_timestamp: str,
    subscription_id: str,
    resource_group: str,
) -> dict:
    """
    Resolves run_id from pipeline_name + event_timestamp, then recursively follows
    any ExecutePipeline activity chains until the leaf failed activity is found.

    Example for Master → Pipeline B → Pipeline C → Copy Activity (Failed):
    Returns the full execution path so the classifier and investigator see the real
    root cause, not just "Execute Pipeline activity failed."
    """
    client = _client(subscription_id)

    ts = _to_utc(event_timestamp)
    window_start = ts - timedelta(minutes=5)
    window_end = ts + timedelta(minutes=30)

    run_filter = RunFilterParameters(
        last_updated_after=window_start,
        last_updated_before=window_end,
        filters=[RunQueryFilter(operand="PipelineName", operator="Equals", values=[pipeline_name])],
    )
    runs = _all_runs(
        lambda p: client.pipeline_runs.query_by_factory(resource_group, factory_name, p), run_filter, "RunStart"
    )
    failed_runs = [r for r in runs if r.status == "Failed"]
    if not failed_runs:
        return {"error": "no_failed_run_found"}

    master_run_id: str | None = _run_at(failed_runs, ts).run_id
    if not master_run_id:
        return {"error": "run_id_unavailable"}
    return _resolve_nested_failure(
        client,
        resource_group,
        factory_name,
        master_run_id,
        pipeline_name,
        window_start,
        window_end,
    )


def _activity_runs(client, resource_group: str, factory_name: str, run_id: str, days: float) -> list:
    """Every activity run of one pipeline run updated in the last `days` days, newest first."""
    return _all_runs(
        lambda p: client.activity_runs.query_by_pipeline_run(resource_group, factory_name, run_id, p),
        _recent(days=days),
        "ActivityRunStart",
    )


def _activity_row(a) -> dict:
    """One activity run as list_activity_runs returns it."""
    # Azure gives a step that a resumed run skipped a status and timing of its own.
    reused = (a.additional_properties or {}).get("recoveryStatus") == "Skipped"
    return {
        "activity_run_id": a.activity_run_id,
        "activity_name": a.activity_name,
        "activity_type": a.activity_type,
        "status": a.status,
        "start": str(a.activity_run_start),
        "end": str(a.activity_run_end),
        "duration_in_ms": a.duration_in_ms,
        **({"reused_from_earlier_run": True} if reused else {}),
    }


def list_activity_runs(
    run_id: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
    days: int = 30,
    status: str | None = None,
    limit: int = 100,
) -> dict:
    """
    Lists every activity in a specific pipeline run — name, type, status, timing, and
    activity_run_id for each. Matches what ADF Studio's monitoring view shows when you
    drill into a run's activity list. Deliberately lightweight: does NOT include
    input/output (can be large, e.g. a Lookup's full returned rows) — call
    get_activity_run_io with a specific activity_run_id from this list to see full
    input/output for just the activities that matter.
    """
    client = _client(subscription_id)
    return {
        "run_id": run_id,
        **_listed(
            "activities",
            lambda p: client.activity_runs.query_by_pipeline_run(resource_group, factory_name, run_id, p),
            _recent(days=days),
            "ActivityRunStart",
            _activity_row,
            status,
            limit,
        ),
    }


def get_activity_run_io(
    activity_run_id: str,
    run_id: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
    days: int = 30,
) -> dict:
    """
    Raw input/output payload for one specific activity run — not aggregated
    (get_activity_run_history), not just the error (get_activity_run_error), but the
    actual resolved input parameters and captured output ADF recorded for that exact
    execution. Often the concrete evidence a bare error message doesn't show: the real
    query a Copy/Lookup activity ran after parameter/expression substitution, rows
    affected, or a Lookup's actual returned data — usually essential for `business_logic`/
    `config` diagnosis where the failure is about what data was involved, not just that
    something failed.

    ADF has no "get activity run by id" API — this queries every activity run for the
    given pipeline `run_id` within the last `days` days and picks out the one matching
    `activity_run_id`. Both ids are already surfaced by get_activity_run_error's
    leaf/execution_path, so this is a natural follow-up call, not a fresh lookup.
    """
    client = _client(subscription_id)
    activities = _activity_runs(client, resource_group, factory_name, run_id, days)
    for a in activities:
        if a.activity_run_id == activity_run_id:
            return {
                "activity_run_id": activity_run_id,
                "activity_name": a.activity_name,
                "activity_type": a.activity_type,
                "status": a.status,
                "input": a.input,
                "output": a.output,
                "error": a.error,
            }
    return {"error": "activity_run_not_found", "activity_run_id": activity_run_id, "run_id": run_id}


def get_pipeline_run_status(
    run_id: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
) -> dict:
    """Freshness check before executing an approved rerun."""
    client = _client(subscription_id)
    run = client.pipeline_runs.get(resource_group, factory_name, run_id)
    return {
        "run_id": run_id,
        "pipeline_name": run.pipeline_name,
        "status": run.status,
        "message": run.message,
        "parameters": run.parameters or {},
    }


def _run_row(r) -> dict:
    """One pipeline run as the run-history tools return it."""
    by = r.invoked_by
    return {
        "run_id": r.run_id,
        "status": r.status,
        "start": str(r.run_start),
        "end": str(r.run_end),
        "triggered_by": {"name": getattr(by, "name", None), "type": getattr(by, "invoked_by_type", None)}
        if by
        else None,
    }


def get_pipeline_run_history(
    pipeline_name: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
    days: int = 7,
    status: str | None = None,
    limit: int = 100,
) -> dict:
    """Evidence loop — recent run patterns for a pipeline."""
    client = _client(subscription_id)
    run_filter = _recent(
        days=days, filters=[RunQueryFilter(operand="PipelineName", operator="Equals", values=[pipeline_name])]
    )
    return _listed(
        "runs",
        lambda p: client.pipeline_runs.query_by_factory(resource_group, factory_name, p),
        run_filter,
        "RunStart",
        _run_row,
        status,
        limit,
    )


def list_pipeline_runs(
    factory_name: str,
    subscription_id: str,
    resource_group: str,
    hours: int = 24,
    status: str | None = None,
    limit: int = 100,
) -> dict:
    """Factory-wide run sweep — every pipeline's runs in the window, like ADF Studio's Monitor tab."""
    client = _client(subscription_id)
    run_filter = _recent(hours=hours)
    return _listed(
        "runs",
        lambda p: client.pipeline_runs.query_by_factory(resource_group, factory_name, p),
        run_filter,
        "RunStart",
        lambda r: {"pipeline_name": r.pipeline_name, **_run_row(r)},
        status,
        limit,
    )


def get_pipeline_definition(
    pipeline_name: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
) -> dict:
    """
    Evidence loop — pipeline structure with activity types and ExecutePipeline references only.
    For a failing activity's timeout policy, dataset/linked-service references, or query —
    the fields that usually explain WHY it failed — use get_pipeline_definition_raw instead.
    """
    client = _client(subscription_id)
    pipeline = client.pipelines.get(resource_group, factory_name, pipeline_name)
    if pipeline is None:
        return {"name": pipeline_name, "activities": []}
    activities = []
    for a in pipeline.activities or []:
        entry: dict = {"name": a.name, "type": a.type}
        # The SDK flattens typeProperties.pipeline onto ExecutePipelineActivity.pipeline.
        if pipeline_ref := getattr(getattr(a, "pipeline", None), "reference_name", None):
            entry["references_pipeline"] = pipeline_ref
        activities.append(entry)
    return {"name": pipeline.name, "activities": activities}


def get_activity_run_history(
    pipeline_name: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
    days: int = 7,
) -> dict:
    """
    Returns an aggregated summary of which activities have failed in recent runs of a pipeline.

    Instead of returning raw per-run activity data (expensive in tokens), this aggregates across
    up to 5 recent failed runs and returns per-activity failure counts + most recent error code.
    Useful for identifying recurring activity-level failures without high token cost.

    Returns:
      {
        "pipeline_name": ...,
        "runs_checked": N,
        "failed_activity_summary": [
          {"activity_name": "CopyToSilver", "failure_count": 3,
           "last_error_code": "UserErrorInvalidCredentials", "last_failed_at": "..."},
          ...
        ]
      }
    """
    client = _client(subscription_id)
    now = datetime.now(UTC)
    window_start = now - timedelta(days=days)
    window_end = now

    run_filter = RunFilterParameters(
        last_updated_after=window_start,
        last_updated_before=window_end,
        filters=[RunQueryFilter(operand="PipelineName", operator="Equals", values=[pipeline_name])],
    )
    runs = _all_runs(
        lambda p: client.pipeline_runs.query_by_factory(resource_group, factory_name, p), run_filter, "RunStart"
    )
    failed_runs = [r for r in runs if r.status == "Failed"][:5]  # 5 most recent (runs are newest first)

    def failed_activities(run_id: str) -> list:
        try:
            return _get_failed_activities_for_run(
                client, resource_group, factory_name, run_id, window_start, window_end
            )
        except Exception:
            return []

    with ThreadPoolExecutor(_WORKERS) as pool:
        per_run = list(pool.map(failed_activities, [r.run_id for r in failed_runs if r.run_id]))

    # Per activity: how often it failed, and the error of its latest failure.
    aggregated: dict[str, dict] = {}
    for activities in per_run:
        for a in activities:
            err = a.error or {}
            failed_at = str(a.activity_run_end or a.activity_run_start or "")
            entry = aggregated.setdefault(a.activity_name or "unknown", {"failure_count": 0, "last_failed_at": ""})
            entry["failure_count"] += 1
            if failed_at >= entry["last_failed_at"]:
                entry.update(
                    last_error_code=_err_field(err, "errorCode", "error_code"),
                    last_failure_type=_err_field(err, "failureType", "failure_type"),
                    last_error_source=_err_field(err, "target", "target"),
                    last_activity_run_id=a.activity_run_id,
                    last_failed_at=failed_at,
                )

    summary = [
        {"activity_name": name, **data}
        for name, data in sorted(aggregated.items(), key=lambda x: -x[1]["failure_count"])
    ]
    return {
        "pipeline_name": pipeline_name,
        "runs_checked": len(failed_runs),
        "failed_activity_summary": summary,
    }


def get_pipeline_definition_raw(
    pipeline_name: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
) -> dict:
    """
    Full pipeline definition — every activity's typeProperties (dataset/linked-service
    references via inputs/outputs/linkedServiceName, queries like sqlReaderQuery, source/sink
    settings), policy (timeout/retry), and dependsOn.

    Use during diagnosis, not just before writing a fix: after get_activity_run_error
    identifies the failing activity, call this to see its actual timeout value, the query
    it ran, or which dataset/linked service it touches — usually the concrete evidence for
    WHY it failed. Also the editable structure to feed back into update_pipeline_definition
    (with your modifications applied) once a fix is decided.
    """
    client = _client(subscription_id)
    pipeline = client.pipelines.get(resource_group, factory_name, pipeline_name)
    return _to_wire_dict(pipeline)


def cancel_pipeline_run(
    run_id: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
    reason: str,
) -> dict:
    """
    Cancels a running (or hung) pipeline run. Needed before retrying a fix if a prior
    rerun_pipeline call is stuck rather than cleanly failed — otherwise runs pile up.
    """
    client = _client(subscription_id)
    client.pipeline_runs.cancel(resource_group, factory_name, run_id, is_recursive=True)
    return {"run_id": run_id, "cancelled": True, "reason": reason}


def rerun_pipeline(
    pipeline_name: str,
    factory_name: str,
    subscription_id: str,
    resource_group: str,
    reason: str,
    parameters: dict | None = None,
    run_id: str | None = None,
    from_failed_activity: bool = False,
) -> dict:
    """
    Triggers a new run of the pipeline: a fresh one with `parameters`, or a repeat of `run_id`
    with that run's own parameters, from the start or from where it failed (what ADF Studio's
    Rerun does: both runs are grouped).
    """
    client = _client(subscription_id)
    if not run_id:
        if from_failed_activity:
            return {"error": "run_id_required", "message": "Pass the run_id of the failed run to continue."}
        run = client.pipelines.create_run(resource_group, factory_name, pipeline_name, parameters=parameters or {})
        return {"new_run_id": run.run_id, "reason": reason}
    if parameters:  # Azure would silently ignore them
        return {
            "error": "parameters_with_run_id",
            "message": "A repeat of run_id uses that run's own parameters. For other values, leave run_id out and "
            "pass every parameter.",
        }
    original = client.pipeline_runs.get(resource_group, factory_name, run_id)
    if original.pipeline_name.lower() != pipeline_name.lower():
        return {"error": "run_of_another_pipeline", "run_id": run_id, "pipeline_name": original.pipeline_name}
    run = client.pipelines.create_run(
        resource_group,
        factory_name,
        pipeline_name,
        reference_pipeline_run_id=run_id,
        is_recovery=True,
        start_from_failure=from_failed_activity,
    )
    return {
        "new_run_id": run.run_id,
        "repeats_run_id": run_id,
        "from_failed_activity": from_failed_activity,
        "parameters": original.parameters or {},
        "reason": reason,
    }
