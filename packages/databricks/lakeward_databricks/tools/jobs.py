"""Reading and changing jobs. Every change goes through history.py's saved states."""

from lakeward_core.checkpoints import ensure_baseline, lock, push_snapshot
from lakeward_databricks.tools.workspaces import Workspace

KIND = "job"
_LISTS = ("tasks", "job_clusters", "parameters", "environments")
# What names an element of a job's lists, to compare it with what Databricks stored.
_NAMES = ("task_key", "job_cluster_key", "environment_key", "name", "key")


OUTSIDE_EDIT = (
    "Someone changed this outside this server since its last saved state. Their version was saved as "
    "the newest 'outside-edit' before this update replaced it: check that your definition includes their change."
)


def live(workspace: Workspace, job_id: str) -> dict | None:
    """The whole job as Databricks has it now, or None if there is none."""
    return workspace.find("2.2/jobs/get", _LISTS, job_id=job_id)


def managed(job: dict) -> dict | None:
    """An error if the job belongs to a deployment that would overwrite the change."""
    deployment = job["settings"].get("deployment") or {}
    if not deployment.get("kind"):
        return None
    return {
        "error": "job_is_managed",
        "managed_by": deployment["kind"],
        "source": deployment.get("metadata_file_path"),
        "message": "This job is deployed from source (a Databricks asset bundle or the system). The next deployment "
        "would overwrite a change made here: change the source instead.",
    }


def not_found(job_id: str) -> dict:
    return {"error": "job_not_found", "job_id": job_id}


def _schedule(settings: dict) -> dict:
    """What starts the job: its cron text, or the kind of trigger. Newer jobs have a list of `triggers`."""
    triggers = list(settings.get("triggers") or [settings.get("trigger") or {}])
    for kind in ("schedule", "continuous"):
        if old := settings.get(kind):
            triggers.append({kind: old, "pause_status": old.get("pause_status")})
    triggers = [t for t in triggers if t]
    starts = [
        value.get("quartz_cron_expression", kind) if isinstance(value, dict) else kind
        for trigger in triggers
        for kind, value in trigger.items()
        if kind not in ("pause_status", "overrides")
    ]
    paused = all(t.get("pause_status") == "PAUSED" for t in triggers)
    return {"schedule": ", ".join(starts) or None, "paused": ("PAUSED" if paused else "UNPAUSED") if triggers else None}


def list_jobs(workspace: Workspace, name: str | None = None, limit: int = 100) -> dict:
    jobs, token = [], None
    while True:
        page = workspace.get("2.2/jobs/list", name=name, limit=100, page_token=token)
        jobs += page.get("jobs", [])
        token = page.get("next_page_token")
        if not token or len(jobs) > limit:
            break
    rows = []
    for job in jobs[:limit]:
        settings = job.get("settings", {})
        row = {"job_id": str(job["job_id"]), "name": settings.get("name"), "creator": job.get("creator_user_name")}
        rows.append({**row, **_schedule(settings)})
    more = {"more": f"Only {limit} are listed; there are more. Give a name, or raise limit."}
    return {"jobs": rows, **(more if token or len(jobs) > limit else {})}


def get_job_definition(workspace: Workspace, job_id: str) -> dict:
    job = live(workspace, job_id)
    if job is None:
        return not_found(job_id)
    deployed = managed(job)
    return {
        "job_id": job_id,
        "runs_as": job.get("run_as_user_name"),
        "creator": job.get("creator_user_name"),
        **({"managed_by": deployed["managed_by"], "source": deployed["source"]} if deployed else {}),
        "definition": job["settings"],
    }


def missing(sent, stored, path: str = "", values: bool = False) -> list[str]:
    """Fields and list elements of `sent` that `stored` doesn't have; with `values`, also those with another value."""
    if isinstance(sent, dict) and isinstance(stored, dict):
        found = []
        for key, value in sent.items():
            here = f"{path}.{key}" if path else key
            if key not in stored:
                found += [here] if value not in (None, False, 0, "", [], {}) else []
            else:
                found += missing(value, stored[key], here, values)
        return found
    if isinstance(sent, list) and isinstance(stored, list):
        found = []
        for i, item in enumerate(sent):
            other = stored[i] if i < len(stored) else None
            name = next((n for n in _NAMES if isinstance(item, dict) and n in item), None)
            if name:
                other = next((s for s in stored if isinstance(s, dict) and s.get(name) == item[name]), None)
            here = f"{path}[{item[name] if name else i}]"
            found += [here] if other is None else missing(item, other, here, values)
        return found
    return [path] if values and sent not in (None, "") and str(sent) != str(stored) else []


def _unwrapped(definition: dict) -> dict:
    """The job's settings. The Jobs API and the UI's JSON view wrap them in {"settings": ...} or {"new_settings": ...}."""
    settings = definition.get("settings") or definition.get("new_settings") or definition
    if "deployment" not in settings:
        return settings
    # Copied from a bundle's job: the copy isn't the bundle's, and marked as such it couldn't be changed here.
    return {k: v for k, v in settings.items() if k not in ("deployment", "edit_mode")}


def _notes(sent: dict, before: dict | None, after: dict) -> dict:
    """What the caller wouldn't expect about the stored job, if anything."""
    notes = {}
    if not_stored := missing(sent, after["settings"], values=True):
        notes["not_stored"] = not_stored
    if before:
        if removed := missing(before["settings"], after["settings"]):
            notes["removed_settings"] = removed
        if before.get("run_as_user_name") != after.get("run_as_user_name"):
            notes["runs_as_changed"] = {"from": before.get("run_as_user_name"), "to": after.get("run_as_user_name")}
    return notes


def name_taken(workspace: Workspace, name: str) -> dict | None:
    """Databricks allows two jobs with one name. Refused here: after a lost answer, a second try
    would leave two jobs running on the same schedule."""
    same = workspace.get("2.2/jobs/list", name=name, limit=1).get("jobs")
    return {"error": "job_already_exists", "name": name, "job_id": str(same[0]["job_id"])} if same else None


def create_job(workspace: Workspace, definition: dict, reason: str, state_name: str | None = None) -> dict:
    settings = _unwrapped(definition)
    name = settings.get("name")
    if not name:
        return {"error": "name_missing", "message": "Give the job a `name`, so it can be found again."}
    with lock(KIND, history_host(workspace), f"new {name}"):
        if error := name_taken(workspace, name):
            return error
        job_id = str(workspace.post("2.2/jobs/create", settings)["job_id"])
        # Recorded only once the create succeeded, so a refused create leaves no history.
        target = (KIND, history_host(workspace), job_id)
        push_snapshot(
            *target,
            definition=None,
            reason=reason,
            change_summary="job did not exist",
            state_name="before-creation",
            action="create",
        )
        job = live(workspace, job_id)
        saved = push_snapshot(
            *target,
            definition=job["settings"],
            reason=reason,
            change_summary="job created",
            state_name=state_name or "created",
        )
    return {
        "job_id": job_id,
        "name": name,
        "created": True,
        "reason": reason,
        "saved_state_name": saved["state_name"],
        **_notes(settings, None, job),
    }


def history_host(workspace: Workspace) -> str:
    """History is kept by workspace, not by profile name: a profile can be renamed or point elsewhere.
    With the id, because workspaces can share a host, and a job id is only unique within one."""
    return f"{workspace.host}_{workspace.id}".replace(":", "_") if workspace.id else workspace.host.replace(":", "_")


def update_job_definition(
    workspace: Workspace, job_id: str, definition: dict, reason: str, change_summary: str, state_name: str | None = None
) -> dict:
    settings = _unwrapped(definition)
    target = (KIND, history_host(workspace), job_id)
    with lock(*target):
        before = live(workspace, job_id)
        if before is None:
            return not_found(job_id)
        if error := managed(before):
            return {**error, "job_id": job_id}
        # The whole job is replaced, so a definition with only the changed fields would erase the rest.
        if cut := [k for k in ("name", "tasks") if before["settings"].get(k) and not settings.get(k)]:
            return {
                "error": "definition_incomplete",
                "missing": cut,
                "message": "Send the whole definition from get_job_definition with your edits, not only the changes.",
            }
        edited = ensure_baseline(*target, before["settings"], reason)
        workspace.post("2.2/jobs/reset", {"job_id": int(job_id), "new_settings": settings})
        after = live(workspace, job_id)
        saved = push_snapshot(
            *target, definition=after["settings"], reason=reason, change_summary=change_summary, state_name=state_name
        )
    return {
        "job_id": job_id,
        "updated": True,
        "reason": reason,
        "change_summary": change_summary,
        "saved_state_name": saved["state_name"],
        **_notes(settings, before, after),
        **({"outside_edit_replaced": OUTSIDE_EDIT} if edited else {}),
    }


def delete_job(workspace: Workspace, job_id: str, reason: str, confirm_delete: bool = False) -> dict:
    target = (KIND, history_host(workspace), job_id)
    with lock(*target):
        job = live(workspace, job_id)
        if job is None:
            return not_found(job_id)
        if error := managed(job):
            return {**error, "job_id": job_id}
        if not confirm_delete:
            return {
                "requires_confirmation": True,
                "would": "delete",
                "job_id": job_id,
                "name": job["settings"].get("name"),
                "message": "Ask the human before deleting this job, and call again with confirm_delete=true only after "
                "they agree. back_definition can create it again from its definition, but as a new job: with a new "
                "id, without its run history and permissions, and running as whoever restores it unless the "
                "definition has a run_as.",
            }
        ensure_baseline(*target, job["settings"], reason)
        workspace.post("2.2/jobs/delete", {"job_id": int(job_id)})
        push_snapshot(
            *target,
            definition=None,
            reason=reason,
            change_summary="job deleted",
            state_name="deleted",
            action="create",
            details={"ran_as": job.get("run_as_user_name")},
        )
    return {"job_id": job_id, "name": job["settings"].get("name"), "deleted": True, "reason": reason}
