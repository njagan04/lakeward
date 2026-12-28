"""Reading, starting and repairing job runs, and finding the real error behind a failed one."""

import re
import uuid
from datetime import UTC, datetime, timedelta

import requests
from databricks.sdk.errors import DatabricksError

from lakeward_databricks.tools.workspaces import Workspace

_LISTS = ("tasks", "iterations", "job_clusters", "job_parameters", "repair_history")
_TEXT = 4000  # characters kept of each trace and log
_BRANCHES = 10  # failed tasks looked into per run
_DEPTH = 5  # levels of jobs that run jobs
# Not failures of the task itself: it never ran, because of another one.
_KNOCK_ON = ("UPSTREAM_FAILED", "UPSTREAM_CANCELED")
# Ended without a failure to look into.
_STOPPED = ("CANCELED", "SKIPPED", "MAXIMUM_CONCURRENT_RUNS_REACHED")
_PAGE = 24  # Databricks: "less than 25"
_FINE = ("SUCCESS", "EXCLUDED", "DISABLED")


def shown_time(ms: int | None) -> str | None:
    return datetime.fromtimestamp(ms / 1000, UTC).isoformat(timespec="seconds") if ms else None


def _result(run: dict) -> str | None:
    """SUCCESS, FAILED, ... once it ended, else RUNNING, PENDING, QUEUED, ..."""
    state = run.get("state", {})
    return state.get("result_state") or state.get("life_cycle_state")


def _row(run: dict) -> dict:
    return {
        "run_id": str(run["run_id"]),
        "job_id": str(run["job_id"]) if "job_id" in run else None,
        "name": run.get("run_name"),
        "result": _result(run),
        "message": run.get("state", {}).get("state_message") or None,
        "start": shown_time(run.get("start_time")),
        "end": shown_time(run.get("end_time")),
        "started_by": run.get("trigger"),
        "url": run.get("run_page_url"),
    }


def _run(workspace: Workspace, run_id: str, **query) -> dict | None:
    return workspace.find("2.2/jobs/runs/get", _LISTS, run_id=run_id, **query)


def _not_found(run_id: str) -> dict:
    return {"error": "run_not_found", "run_id": run_id, "message": "Databricks keeps runs for 60 days."}


def list_job_runs(
    workspace: Workspace,
    job_id: str | None = None,
    hours: float | None = None,
    status: str | None = None,
    limit: int = 100,
) -> dict:
    # What runs now is listed whenever it started: a run stuck since yesterday is the one looked for.
    hours = hours or (None if status == "RUNNING" else 24)
    since = datetime.now(UTC) - timedelta(hours=hours) if hours else None
    query = {
        "job_id": job_id,
        "limit": _PAGE,
        "start_time_from": int(since.timestamp() * 1000) if since else None,
        # Databricks filters by "ended or not" only; the exact result is picked here.
        "active_only": "true" if status == "RUNNING" else None,
        "completed_only": "true" if status not in (None, "RUNNING") else None,
    }
    rows, token = [], None
    while len(rows) <= limit:
        page = workspace.get("2.2/jobs/runs/list", **query, page_token=token)
        rows += [_row(r) for r in page.get("runs", []) if status in (None, "RUNNING", _result(r))]
        if not (token := page.get("next_page_token")):
            break
    more = {"more": f"Only the newest {limit} are listed; there are more. Narrow the time or status, or raise limit."}
    return {"runs": rows[:limit], **(more if len(rows) > limit else {})}


def _latest(tasks: list[dict]) -> list[dict]:
    """The last attempt of each task: retries and repairs add one each."""
    last: dict[str, dict] = {}
    for task in tasks:
        key = task.get("task_key")
        if key not in last or task.get("attempt_number", 0) >= last[key].get("attempt_number", 0):
            last[key] = task
    return list(last.values())


def get_run(workspace: Workspace, run_id: str) -> dict:
    run = _run(workspace, run_id)
    if run is None:
        return _not_found(run_id)
    return {
        **_row(run),
        "parameters": {p["name"]: p.get("value", p.get("default")) for p in run.get("job_parameters", [])}
        or run.get("overriding_parameters")
        or {},
        "tasks": [
            {
                "task_key": t.get("task_key"),
                "run_id": str(t["run_id"]),
                "result": _result(t),
                "attempt": t.get("attempt_number", 0),
                "start": shown_time(t.get("start_time")),
                "end": shown_time(t.get("end_time")),
            }
            for t in _latest(run.get("tasks", []))
        ],
    }


def _clean(text: str | None, keep_end: bool = False) -> str | None:
    """Without terminal colours, and cut: a trace says what happened at its end."""
    if not text:
        return None
    text = re.sub(r"\x1b\[[0-9;]*m", "", text)
    if len(text) <= _TEXT:
        return text
    return f"[... cut ...]\n{text[-_TEXT:]}" if keep_end else f"{text[:_TEXT]}\n[... cut ...]"


def _broken(run: dict) -> bool:
    result = _result(run)
    ended = run.get("state", {}).get("life_cycle_state") in ("TERMINATED", "SKIPPED", "INTERNAL_ERROR")
    return ended and result not in _FINE


def _errors(workspace: Workspace, run: dict, path: list[str], depth: int, cut: list[str]) -> list[dict]:
    """The error of every task that failed by itself, following jobs that run jobs and loops.
    What isn't shown is added to `cut`."""
    tasks = [t for t in _latest(run.get("tasks", [])) if _broken(t)] or [run]
    own = [t for t in tasks if _result(t) not in _KNOCK_ON] or tasks
    found = []
    _note_cut(cut, own, path, "tasks")
    for task in own[:_BRANCHES]:
        where = [*path, task["task_key"]] if task.get("task_key") else path
        if "for_each_task" in task and depth:
            loop = _run(workspace, str(task["run_id"])) or {}
            if failed := [i for i in loop.get("iterations", []) if _broken(i)]:
                _note_cut(cut, failed, where, "iterations")
                for item in failed[:_BRANCHES]:
                    found.append(_error(workspace, item, where, depth, cut))
                continue
        found.append(_error(workspace, task, where, depth, cut))
    flat = []
    for error in found:
        flat += error if isinstance(error, list) else [error]
    return flat


def _note_cut(cut: list[str], failed: list[dict], path: list[str], what: str) -> None:
    if len(failed) > _BRANCHES:
        cut.append(f"{len(failed)} {what} failed{' in ' + ' > '.join(path) if path else ''}; {_BRANCHES} are shown.")


def _error(workspace: Workspace, task: dict, path: list[str], depth: int, cut: list[str]) -> dict | list[dict]:
    output, note = {}, None
    try:
        output = workspace.get("2.2/jobs/runs/get-output", run_id=str(task["run_id"]))
    except DatabricksError as exc:  # not every kind of task has an output to read
        note = f"output not available: {exc}"
    child = output.get("run_job_output", {}).get("run_id")
    if child and depth:
        try:
            run = _run(workspace, str(child))
        except DatabricksError as exc:  # it may belong to someone else
            run, note = None, f"the run it started, {child}, is not available: {exc}"
        if run and _broken(run):
            return _errors(workspace, run, path, depth - 1, cut)
    state = task.get("state", {})
    details = task.get("status", {}).get("termination_details", {})
    error, message = _clean(output.get("error")), state.get("state_message") or details.get("message")
    row = {
        "task": " > ".join(path) or None,
        "run_id": str(task["run_id"]),
        "result": _result(task),
        "code": details.get("code"),
        "error": error or message,
        # For a skipped run the error only says that it was skipped; the reason is here.
        "message": message if error and message and message not in error else None,
        "error_trace": _clean(output.get("error_trace"), keep_end=True),
        "logs": _clean(output.get("logs"), keep_end=True),
        "url": task.get("run_page_url"),
        "note": note,
    }
    return {k: v for k, v in row.items() if v is not None}


def get_run_error(workspace: Workspace, run_id: str | None = None, job_id: str | None = None) -> dict:
    if run_id is None:
        if job_id is None:
            return {"error": "run_id_or_job_id_missing"}
        run_id = _last_failed(workspace, job_id)
        if run_id is None:
            return {
                "job_id": job_id,
                "errors": [],
                "note": "None of its latest runs failed (cancelled and skipped ones not counted).",
            }
    run = _run(workspace, run_id)
    if run is None:
        return _not_found(run_id)
    if not _broken(run) and not any(_broken(t) for t in _latest(run.get("tasks", []))):
        return {**_row(run), "errors": [], "note": "This run did not fail."}
    failed = [t for t in _latest(run.get("tasks", [])) if _broken(t)]
    skipped = [t["task_key"] for t in failed if _result(t) in _KNOCK_ON]
    cut: list[str] = []
    return {
        **_row(run),
        "errors": _errors(workspace, run, [], _DEPTH, cut),
        **({"not_run_because_of_these": skipped} if skipped else {}),
        **({"more": " ".join(cut)} if cut else {}),
    }


def _last_failed(workspace: Workspace, job_id: str) -> str | None:
    token = None
    for _ in range(5):
        page = workspace.get("2.2/jobs/runs/list", job_id=job_id, limit=_PAGE, completed_only="true", page_token=token)
        for run in page.get("runs", []):
            if _broken(run) and _result(run) not in _STOPPED:
                return str(run["run_id"])
        if not (token := page.get("next_page_token")):
            break
    return None


def run_job(workspace: Workspace, job_id: str, reason: str, parameters: dict | None = None) -> dict:
    body = {"job_id": int(job_id), "idempotency_token": uuid.uuid4().hex}
    if parameters:
        body["job_parameters"] = parameters
    try:
        run = workspace.post("2.2/jobs/run-now", body)
    except (requests.ConnectionError, requests.Timeout):
        # The answer was lost. The same token returns the run that was started, instead of starting a second.
        run = workspace.post("2.2/jobs/run-now", body)
    return {"job_id": job_id, "run_id": str(run["run_id"]), "started": True, "reason": reason}


def cancel_run(workspace: Workspace, run_id: str, reason: str) -> dict:
    workspace.post("2.2/jobs/runs/cancel", {"run_id": int(run_id)})
    return {"run_id": run_id, "cancelling": True, "reason": reason}


def repair_run(workspace: Workspace, run_id: str, reason: str) -> dict:
    run = _run(workspace, run_id, include_history="true")
    if run is None:
        return _not_found(run_id)
    body = {"run_id": int(run_id), "rerun_all_failed_tasks": True, "rerun_dependent_tasks": True}
    # A second repair has to name the one before it, so two people can't repair on top of each other.
    if repairs := [r for r in run.get("repair_history", []) if r.get("id")]:
        body["latest_repair_id"] = max(repairs, key=lambda r: r.get("start_time", 0))["id"]
    repair = workspace.post("2.2/jobs/runs/repair", body)
    return {"run_id": run_id, "repair_id": str(repair["repair_id"]), "started": True, "reason": reason}
