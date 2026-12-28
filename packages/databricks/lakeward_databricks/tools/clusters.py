"""Reading, starting, stopping and changing all-purpose clusters: the ones people share. A job's own
cluster belongs to the job's definition."""

from databricks.sdk.errors import DatabricksError

from lakeward_core import checkpoints
from lakeward_databricks.tools.jobs import OUTSIDE_EDIT, history_host, missing
from lakeward_databricks.tools.runs import shown_time
from lakeward_databricks.tools.workspaces import Workspace

KIND = "cluster"
_SOURCES = ["UI", "API"]  # the others are made by jobs, pipelines and the like
# Of an event's details. Not the attributes: they repeat the whole definition.
_DETAILS = (
    "user",
    "reason",
    "cause",
    "driver_state_message",
    "init_scripts",
    "current_num_workers",
    "target_num_workers",
    "did_not_expand_reason",
)


def _live(workspace: Workspace, cluster_id: str) -> tuple[dict, dict | None]:
    """(the cluster, None), or ({}, why it can't be used here)."""
    cluster = workspace.find("2.1/clusters/get", cluster_id=cluster_id)
    if cluster is None:
        message = "Databricks forgets a cluster 30 days after it stopped, unless it is pinned."
        return {}, {"error": "cluster_not_found", "cluster_id": cluster_id, "message": message}
    if cluster.get("cluster_source") not in _SOURCES:
        return {}, {
            "error": "cluster_is_managed",
            "cluster_id": cluster_id,
            "managed_by": cluster.get("cluster_source"),
            "message": "This cluster belongs to a job, a pipeline or another service. Change it in the definition of "
            "that; to stop a job's cluster, cancel the run.",
        }
    return cluster, None


def _definition(cluster: dict) -> dict:
    """What the user set (`spec`), with the size the cluster has now: a resize isn't an edit, and an
    update made from the old size would undo it. The fields around `spec` also hold what Databricks filled in."""
    spec, scale = dict(cluster["spec"]), cluster.get("autoscale")
    if scale:
        spec.pop("num_workers", None)
        size = {k: scale[k] for k in ("min_workers", "max_workers") if k in scale}
        return {**spec, "autoscale": {**(spec.get("autoscale") or {}), **size}}
    if cluster.get("num_workers") is not None:
        spec.pop("autoscale", None)
        return {**spec, "num_workers": cluster["num_workers"]}
    return spec


def _editable(workspace: Workspace, cluster_id: str) -> tuple[dict, dict | None]:
    cluster, error = _live(workspace, cluster_id)
    if not error and not cluster.get("spec"):
        message = (
            "Databricks returned no definition for this cluster, so a change could not be undone. Change it there."
        )
        return {}, {"error": "no_definition", "cluster_id": cluster_id, "message": message}
    return cluster, error


def _row(cluster: dict) -> dict:
    scale = cluster.get("autoscale")
    return {
        "cluster_id": cluster["cluster_id"],
        "name": cluster.get("cluster_name"),
        "state": cluster.get("state"),
        "spark_version": cluster.get("spark_version"),
        "node_type": cluster.get("node_type_id"),
        "workers": f"{scale.get('min_workers')}-{scale.get('max_workers')}" if scale else cluster.get("num_workers"),
        "stops_after_idle_minutes": cluster.get("autotermination_minutes") or None,
        "creator": cluster.get("creator_user_name"),
    }


def list_clusters(workspace: Workspace, limit: int = 100) -> dict:
    query = {"filter_by": {"cluster_sources": _SOURCES}, "page_size": 100}
    clusters = workspace.get_all("2.1/clusters/list", ("clusters",), **query).get("clusters", [])
    more = {"more": f"Only {limit} of {len(clusters)} are listed. Raise limit."} if len(clusters) > limit else {}
    return {"clusters": [_row(c) for c in clusters[:limit]], **more}


def get_cluster_definition(workspace: Workspace, cluster_id: str) -> dict:
    cluster, error = _live(workspace, cluster_id)
    if error:
        return error
    ended = (
        cluster.get("termination_reason") if cluster.get("state") in ("TERMINATING", "TERMINATED", "ERROR") else None
    )
    return {
        **_row(cluster),
        "state_message": cluster.get("state_message") or None,
        **({"termination_reason": ended} if ended else {}),
        "last_started": shown_time(cluster.get("last_restarted_time") or cluster.get("start_time")),
        "definition": _definition(cluster) if cluster.get("spec") else None,
    }


def get_cluster_events(workspace: Workspace, cluster_id: str, limit: int = 50) -> dict:
    if (error := _live(workspace, cluster_id)[1]) and error["error"] == "cluster_not_found":
        return error  # the events of a job's own cluster are fine to read
    events, token = [], None
    while len(events) <= limit:
        body = {"cluster_id": cluster_id, "order": "DESC", "page_size": 100, **({"page_token": token} if token else {})}
        page = workspace.post("2.1/clusters/events", body)
        events += page.get("events", [])
        if not (token := page.get("next_page_token")):
            break
    rows = [
        {
            "time": shown_time(e.get("timestamp")),
            "type": e.get("type"),
            **{k: v for k, v in (e.get("details") or {}).items() if k in _DETAILS},
        }
        for e in events[:limit]
    ]
    more = {"more": f"Only the newest {limit} are listed; there are more. Raise limit."} if len(events) > limit else {}
    return {"cluster_id": cluster_id, "events": rows, **more}


def _switch(workspace: Workspace, cluster_id: str, reason: str, action: str, allowed: tuple[str, ...]) -> dict:
    cluster, error = _live(workspace, cluster_id)
    if error:
        return error
    answer = {"cluster_id": cluster_id, "name": cluster.get("cluster_name"), "was": cluster.get("state")}
    if cluster.get("state") not in allowed:
        return {**answer, "error": "wrong_state", "message": f"Only possible when it is {' or '.join(allowed)}."}
    # Databricks calls it delete, but the cluster stays and can be started again.
    path = "delete" if action == "terminate" else action
    workspace.post(f"2.1/clusters/{path}", {"cluster_id": cluster_id})
    idle = {"stops_after_idle_minutes": cluster.get("autotermination_minutes") or "never"}
    message = "This takes some minutes: get_cluster_definition shows the state."
    return {**answer, "requested": action, "reason": reason, **(idle if action == "start" else {}), "message": message}


def start_cluster(workspace: Workspace, cluster_id: str, reason: str) -> dict:
    return _switch(workspace, cluster_id, reason, "start", ("TERMINATED",))


def restart_cluster(workspace: Workspace, cluster_id: str, reason: str) -> dict:
    return _switch(workspace, cluster_id, reason, "restart", ("RUNNING",))


def terminate_cluster(workspace: Workspace, cluster_id: str, reason: str) -> dict:
    return _switch(workspace, cluster_id, reason, "terminate", ("RUNNING", "PENDING", "RESIZING", "RESTARTING"))


def _not_now(cluster: dict, confirm_restart: bool) -> dict | None:
    """Why the definition can't be changed at this moment, if so."""
    answer = {"cluster_id": cluster["cluster_id"], "name": cluster.get("cluster_name")}
    if cluster.get("state") == "TERMINATED" or (cluster.get("state") == "RUNNING" and confirm_restart):
        return None
    if cluster.get("state") == "RUNNING":
        return {
            **answer,
            "requires_confirmation": True,
            "would": "restart",
            "message": "The cluster is running, and a change restarts it: everything that runs on it now is stopped, "
            "other people's work too. Ask the human, and call again with confirm_restart=true only after they agree. "
            "Or change it once it is terminated: that restarts nothing.",
        }
    message = "Databricks changes a cluster only when it is RUNNING or TERMINATED. " + (
        "This one is broken: read get_cluster_events and tell the human."
        if cluster.get("state") in ("ERROR", "UNKNOWN")
        else "Try again later."
    )
    return {**answer, "error": "wrong_state", "state": cluster.get("state"), "message": message}


def _edit(workspace: Workspace, cluster_id: str, definition: dict) -> None:
    workspace.post("2.1/clusters/edit", {**definition, "cluster_id": cluster_id})


def _read_back(workspace: Workspace, cluster_id: str) -> dict | None:
    """None if it can't be read: the change was made, so that is not a failure (OSError: the connection)."""
    try:
        return _definition(workspace.get("2.1/clusters/get", cluster_id=cluster_id))
    except (DatabricksError, OSError, KeyError):
        return None


def update_cluster_definition(
    workspace: Workspace,
    cluster_id: str,
    definition: dict,
    reason: str,
    change_summary: str,
    confirm_restart: bool = False,
    state_name: str | None = None,
) -> dict:
    definition = {k: v for k, v in definition.items() if k != "cluster_id"}
    target = (KIND, history_host(workspace), cluster_id)
    with checkpoints.lock(*target):
        cluster, error = _editable(workspace, cluster_id)
        if error:
            return error
        before = _definition(cluster)
        # The whole definition is replaced, so one with only the changed fields would erase the rest.
        if cut := [k for k in ("cluster_name", "spark_version") if before.get(k) and not definition.get(k)]:
            return {
                "error": "definition_incomplete",
                "missing": cut,
                "message": "Send the whole definition from get_cluster_definition with your edits, not only the changes.",
            }
        if wait := _not_now(cluster, confirm_restart):
            return wait
        edited = checkpoints.ensure_baseline(*target, before, reason)
        _edit(workspace, cluster_id, definition)
        after = _read_back(workspace, cluster_id)
        if after is None:  # a second try would restart it again
            message = "The change was made, but could not be read back. Don't repeat it: check get_cluster_definition."
            return {"cluster_id": cluster_id, "updated": True, "warning": message}
        saved = checkpoints.push_snapshot(
            *target, definition=after, reason=reason, change_summary=change_summary, state_name=state_name
        )
    not_stored, removed = missing(definition, after, values=True), missing(before, after)
    return {
        "cluster_id": cluster_id,
        "updated": True,
        "restarted": cluster["state"] == "RUNNING",
        "reason": reason,
        "change_summary": change_summary,
        "saved_state_name": saved["state_name"],
        **({"not_stored": not_stored} if not_stored else {}),
        **({"removed_settings": removed} if removed else {}),
        **({"outside_edit_replaced": OUTSIDE_EDIT} if edited else {}),
    }


def move(
    workspace: Workspace,
    cluster_id: str,
    reason: str,
    confirm_restart: bool = False,
    state_name: str | None = None,
    direction: str | None = None,
    **_,
) -> dict:
    """Undo, redo and rollback (see history.py). A cluster's history never includes creating or deleting it."""
    target = (KIND, history_host(workspace), cluster_id)
    with checkpoints.lock(*target):
        cluster, error = _editable(workspace, cluster_id)
        if error:
            return error

        def apply(definition: dict) -> dict | None:
            if wait := _not_now(cluster, confirm_restart):
                return wait
            _edit(workspace, cluster_id, definition)
            return None

        result = checkpoints.navigate(
            *target,
            "cluster_id",
            direction,
            reason,
            confirm_delete=False,
            delete_fn=lambda: None,
            apply_fn=apply,
            live_fn=lambda: _definition(cluster),
            state_name=state_name,
            read_back_fn=lambda: _read_back(workspace, cluster_id),
        )
    return {**result, "restarted": cluster["state"] == "RUNNING"} if "moved_to" in result else result
