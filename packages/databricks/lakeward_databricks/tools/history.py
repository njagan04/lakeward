"""Undo, redo, rollback and saved states, of jobs and clusters. The first argument after the
workspace is the kind of resource, as in the other Lakeward servers."""

from databricks.sdk.errors import DatabricksError

from lakeward_core import checkpoints
from lakeward_databricks.tools import clusters, jobs
from lakeward_databricks.tools.workspaces import Workspace


def list_snapshots(workspace: Workspace, resource_type: str, id: str) -> dict:
    return {
        f"{resource_type}_id": id,
        "states": checkpoints.list_snapshots(resource_type, jobs.history_host(workspace), id),
    }


def rollback_definition(workspace: Workspace, resource_type: str, id: str, **args) -> dict:
    return _MOVES[resource_type](workspace, id, **args)


def back_definition(workspace: Workspace, resource_type: str, id: str, **args) -> dict:
    return _MOVES[resource_type](workspace, id, direction="back", **args)


def forward_definition(workspace: Workspace, resource_type: str, id: str, **args) -> dict:
    return _MOVES[resource_type](workspace, id, direction="forward", **args)


def _move_job(
    workspace: Workspace,
    job_id: str,
    reason: str,
    confirm_delete: bool = False,
    state_name: str | None = None,
    direction: str | None = None,
    **_,
) -> dict:
    if not job_id.isdigit():
        return jobs.not_found(job_id)
    target = (jobs.KIND, jobs.history_host(workspace), job_id)
    new_id = None

    with checkpoints.lock(*target):
        job = jobs.live(workspace, job_id)
        if job and (error := jobs.managed(job)):
            return {**error, "job_id": job_id}

        def apply(definition: dict) -> dict | None:
            nonlocal new_id
            if job:
                workspace.post("2.2/jobs/reset", {"job_id": int(job_id), "new_settings": definition})
            else:  # it was deleted, and Databricks never gives an id out twice
                if error := jobs.name_taken(workspace, definition.get("name")):
                    message = "A job with this name exists: maybe this one, restored before. Nothing was created."
                    return {**error, "was_job_id": job_id, "message": message}
                new_id = str(workspace.post("2.2/jobs/create", definition)["job_id"])
            return None

        def read_back() -> dict | None:
            try:
                return (jobs.live(workspace, new_id or job_id) or {}).get("settings")
            except (DatabricksError, OSError):  # the move was made; a new job_id must still be told
                return None

        def delete() -> None:
            if job:
                workspace.post("2.2/jobs/delete", {"job_id": int(job_id)})

        result = checkpoints.navigate(
            *target,
            "job_id",
            direction,
            reason,
            confirm_delete,
            delete_fn=delete,
            apply_fn=apply,
            live_fn=lambda: job["settings"] if job else None,
            state_name=state_name,
            read_back_fn=read_back,
        )
        if new_id is None:
            return result
        states = checkpoints.list_snapshots(*target)
        ran_as = next((s.get("ran_as") for s in reversed(states) if s["action"] == "create"), None)
        answer = {
            **result,
            "job_id": new_id,
            "recreated": True,
            "was_job_id": job_id,
            "message": "The job was deleted, so it is a new job now: use the new job_id. Its history of changes moved "
            "along; its runs and permissions did not. Its schedule is active again if it was before.",
        }
        try:
            checkpoints.move_history(*target, new_id)
        except OSError as exc:  # on Windows a folder can't be renamed while a file in it is open
            answer["history_warning"] = f"Its history stayed under the old job_id ({type(exc).__name__})."
    runs_as = (jobs.live(workspace, new_id) or {}).get("run_as_user_name")
    changed = {"runs_as_changed": {"from": ran_as, "to": runs_as}} if ran_as and ran_as != runs_as else {}
    return {**answer, "runs_as": runs_as, **changed}


_MOVES = {jobs.KIND: _move_job, clusters.KIND: clusters.move}
