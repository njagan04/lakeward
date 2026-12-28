"""Reading jobs."""

from lakeward_databricks.tools.workspaces import Workspace

_LISTS = ("tasks", "job_clusters", "parameters", "environments")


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
