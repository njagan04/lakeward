"""Reading, starting, stopping and changing all-purpose clusters: the ones people share. A job's own
cluster belongs to the job's definition."""

from lakeward_databricks.tools.runs import shown_time
from lakeward_databricks.tools.workspaces import Workspace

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
