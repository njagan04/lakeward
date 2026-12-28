"""
Smoke test: every tool against a real workspace, through the server.

    python packages/databricks/scripts/smoke.py --workspace <profile or host>

It creates jobs named lakeward-test-<random>-..., and deletes them at the end; it never changes
another job. The tasks that run only compare values or point to a notebook that doesn't exist, so
they need next to no compute. Saved states go to a temporary folder.

    --cluster    also creates one small cluster, runs it for some minutes, and deletes it for good.
                 This costs money. Only the cluster part runs then.
"""

import argparse
import asyncio
import json
import os
import tempfile
import time
import uuid

parser = argparse.ArgumentParser()
parser.add_argument("--workspace", required=True)
parser.add_argument("--cluster", action="store_true")
parser.add_argument("--node-type", default="Standard_D4ds_v5", help="for --cluster")
args = parser.parse_args()
state_folder = tempfile.TemporaryDirectory()
os.environ["DATABRICKS_MCP_HOME"] = state_folder.name  # before the server reads it

from lakeward_databricks.server import app  # noqa: E402
from lakeward_databricks.tools import workspaces  # noqa: E402

app.select_tools(read_only=False)
PREFIX = f"lakeward-test-{uuid.uuid4().hex[:6]}"
WHY = {"reason": "Lakeward smoke test"}
created: set[str] = set()
failures: list[str] = []


def call(tool: str, **arguments) -> dict:
    result = asyncio.run(
        app.call_tool(tool, arguments if tool == "list_workspaces" else {"workspace": args.workspace, **arguments})
    )
    text = result.content[0].text
    try:
        answer = json.loads(text)
    except ValueError:
        answer = {"error": text}
    if arguments and tool in ("create_job", "back_definition", "forward_definition", "rollback_definition"):
        if (job_id := answer.get("job_id")) and "error" not in answer:
            created.add(job_id)
    return answer


def check(what: str, ok: bool, shown=None) -> None:
    print("ok  " if ok else "FAIL", what, "" if ok else json.dumps(shown)[:1500], flush=True)
    if not ok:
        failures.append(what)


def move(tool: str, job_id: str, **more) -> dict:
    return call(tool, resource_type="job", id=job_id, **WHY, **more)


def states(job_id: str) -> list[str]:
    return [s["state_name"] for s in call("list_snapshots", resource_type="job", id=job_id)["states"]]


def finished(run_id: str, after_repair: bool = False) -> dict:
    for _ in range(60):
        run = call("get_run", run_id=run_id)
        if run.get("end") and run.get("result") not in ("RUNNING", "PENDING", "QUEUED", "TERMINATING", "BLOCKED"):
            return run
        time.sleep(3)
    return run


def compare(key: str, left: str, *after: str) -> dict:
    task = {"task_key": key, "condition_task": {"op": "EQUAL_TO", "left": left, "right": "1"}}
    return {**task, **({"depends_on": [{"task_key": k, "outcome": "true"} for k in after]} if after else {})}


def missing_notebook(key: str, **more) -> dict:
    return {"task_key": key, "notebook_task": {"notebook_path": f"/Shared/{PREFIX}-does-not-exist"}, **more}


def reading() -> None:
    listed = call("list_workspaces")["workspaces"]
    check("list_workspaces", bool(listed), listed)
    check("whoami", bool(call("whoami").get("user_name")))
    jobs = call("list_jobs", limit=5)
    check("list_jobs", "jobs" in jobs, jobs)
    for status in (None, "RUNNING", "FAILED"):
        runs = call("list_job_runs", limit=30, **({"status": status} if status else {}))
        check(f"list_job_runs {status}", "runs" in runs, runs)
    check("a missing job", call("get_job_definition", job_id="1").get("error") == "job_not_found")
    check("a missing run", call("get_run", run_id="1").get("error") == "run_not_found")


def changing() -> None:
    """A job with what Databricks is likely to fill in or reorder. Never run."""
    definition = {
        "name": f"{PREFIX}-definition",
        "description": "v1",
        "schedule": {"quartz_cron_expression": "0 0 2 * * ?", "timezone_id": "UTC", "pause_status": "PAUSED"},
        "tags": {"purpose": "smoke-test"},
        "parameters": [{"name": "day", "default": "today"}, {"name": "area", "default": "all"}],
        "job_clusters": [
            {
                "job_cluster_key": "main",
                "new_cluster": {
                    "spark_version": "15.4.x-scala2.12",
                    "node_type_id": "Standard_D4ds_v5",
                    "num_workers": 1,
                },
            }
        ],
        "tasks": [
            missing_notebook("second", job_cluster_key="main", depends_on=[{"task_key": "first"}]),
            missing_notebook("first", job_cluster_key="main"),
        ],
    }
    new = call("create_job", definition=definition, **WHY)
    check("create_job", new.get("created") is True and "not_stored" not in new, new)
    job_id = new["job_id"]
    check(
        "a second one is refused", call("create_job", definition=definition, **WHY).get("error") == "job_already_exists"
    )
    v1 = call("get_job_definition", job_id=job_id)
    edited = {**v1["definition"], "description": "v2", "made_up_setting": True}
    updated = call("update_job_definition", job_id=job_id, definition=edited, change_summary="v2", **WHY)
    check("update_job_definition", updated.get("updated") is True, updated)
    check("a made-up setting is reported", updated.get("not_stored") == ["made_up_setting"], updated)
    for tool, want in (("back_definition", "v1"), ("forward_definition", "v2"), ("back_definition", "v1")):
        moved = move(tool, job_id)
        now = call("get_job_definition", job_id=job_id)["definition"]
        check(f"{tool} to {want}", now.get("description") == want, moved)
    check("a job comes back exactly as it was", now == v1["definition"], [now, v1["definition"]])
    check("no false outside edit", "outside-edit" not in states(job_id), states(job_id))
    asked = call("delete_job", job_id=job_id, **WHY)
    check("delete_job asks first", asked.get("requires_confirmation") is True, asked)
    check("delete_job", call("delete_job", job_id=job_id, confirm_delete=True, **WHY).get("deleted") is True)
    check("it is gone", call("get_job_definition", job_id=job_id).get("error") == "job_not_found")
    back = move("back_definition", job_id)
    check("undo of the delete", back.get("recreated") is True and "history_warning" not in back, back)
    again = back.get("job_id", job_id)
    check(
        "the restored job is the same", call("get_job_definition", job_id=again).get("definition") == v1["definition"]
    )
    moved = move("rollback_definition", again, state_name="v2")
    check(
        "rollback_definition", call("get_job_definition", job_id=again)["definition"].get("description") == "v2", moved
    )
    check("still no false outside edit", "outside-edit" not in states(again), states(again))


def running() -> None:
    """A job starts a job that fails: the diagnosis, the fix and the repair; then a loop."""

    def create(name: str, *tasks: dict) -> str:
        new = call("create_job", definition={"name": f"{PREFIX}-{name}", "tasks": list(tasks)}, **WHY)
        check(f"create_job {name}", "job_id" in new, new)
        return new["job_id"]

    def failed_run(job_id: str) -> tuple[str, dict]:
        run_id = call("run_job", job_id=job_id, **WHY)["run_id"]
        finished(run_id)
        return run_id, call("get_run_error", run_id=run_id)

    child = create(
        "child", compare("fine", "1"), missing_notebook("load", depends_on=[{"task_key": "fine", "outcome": "true"}])
    )
    parent = create("parent", {"task_key": "start", "run_job_task": {"job_id": int(child)}})
    item = {"task_key": "item", "run_job_task": {"job_id": int(child)}, "max_retries": 1}
    loop = create("loop", {"task_key": "each", "for_each_task": {"inputs": "[1, 2]", "concurrency": 2, "task": item}})

    run_id, error = failed_run(parent)
    tasks = [e.get("task") for e in error.get("errors", [])]
    check("the error behind a job started by a job", tasks == ["start > load"], error)
    check("it says what is wrong", "Unable to access the notebook" in str(error["errors"]), error)
    check("the last failed run of a job", call("get_run_error", job_id=parent).get("run_id") == run_id)
    _, error = failed_run(loop)
    check("the errors in a loop", [e.get("task") for e in error.get("errors", [])] == ["each > load"] * 2, error)

    fixed = {"name": f"{PREFIX}-child", "tasks": [compare("fine", "1"), compare("load", "1", "fine")]}
    for attempt, want in ((1, "FAILED"), (2, "SUCCESS")):  # before the fix, then after it
        if attempt == 2:
            call("update_job_definition", job_id=child, definition=fixed, change_summary="fixed", **WHY)
        repaired = call("repair_run", run_id=run_id, **WHY)
        check(f"repair_run {attempt}", repaired.get("started") is True, repaired)
        time.sleep(4)
        run = finished(run_id)
        shown = [(t["attempt"], t["result"]) for t in run["tasks"]]
        check(f"the repaired run: {want}", run.get("result") == want and shown == [(attempt, want)], run)

    again = call("run_job", job_id=loop, **WHY)["run_id"]
    check("cancel_run", call("cancel_run", run_id=again, **WHY).get("cancelling") is True)
    check("the cancelled run ended", bool(finished(again).get("end")))


def cluster() -> None:
    workspace = workspaces.connect(args.workspace)
    spec = {
        "cluster_name": f"{PREFIX}-cluster",
        "spark_version": "15.4.x-scala2.12",
        "node_type_id": args.node_type,
        "num_workers": 0,
        "spark_conf": {"spark.master": "local[*]", "spark.databricks.cluster.profile": "singleNode"},
        "custom_tags": {"ResourceClass": "SingleNode"},
        "autotermination_minutes": 10,
        "data_security_mode": "SINGLE_USER",
    }
    mine = workspace.post("2.1/clusters/create", spec)["cluster_id"]
    try:
        cluster_steps(mine)
    finally:  # delete only stops a cluster; this removes it
        workspace.post("2.1/clusters/permanent-delete", {"cluster_id": mine})
        time.sleep(5)
        left = workspace.find("2.1/clusters/get", cluster_id=mine)
        listed = [c["cluster_id"] for c in call("list_clusters", limit=1000)["clusters"]]
        print("     after the permanent delete:", left and left.get("state"), left and left.get("state_message"))
        check("the test cluster is deleted", mine not in listed, listed)


def cluster_steps(mine: str) -> None:
    def shown() -> dict:
        return call("get_cluster_definition", cluster_id=mine)

    def wait_for(state: str) -> None:
        begin = time.time()
        while (now := shown()).get("state") != state and time.time() - begin < 720:
            time.sleep(10)
        check(f"it is {state} after {time.time() - begin:.0f} s", now.get("state") == state, now)

    def update(idle: int, **more) -> dict:
        definition = {**shown()["definition"], "autotermination_minutes": idle}
        return call(
            "update_cluster_definition",
            cluster_id=mine,
            definition=definition,
            change_summary=f"{idle} min",
            **WHY,
            **more,
        )

    def step(tool: str, **more) -> dict:
        return call(tool, resource_type="cluster", id=mine, **WHY, **more)

    def idle_minutes() -> int:
        return shown()["definition"]["autotermination_minutes"]

    first = shown()
    print("     definition:", json.dumps(first.get("definition")))
    check("list_clusters", mine in [c["cluster_id"] for c in call("list_clusters", limit=1000)["clusters"]])
    busy = update(20, confirm_restart=True)
    check("not changed while it starts", busy.get("error") == "wrong_state", busy)
    check("terminate_cluster", call("terminate_cluster", cluster_id=mine, **WHY).get("requested") == "terminate")
    wait_for("TERMINATED")

    changed = update(20)
    check("update_cluster_definition", changed.get("updated") is True and changed.get("restarted") is False, changed)
    check("nothing lost", not {"not_stored", "removed_settings", "outside_edit_replaced"} & set(changed), changed)
    for tool, want in (("back_definition", 10), ("forward_definition", 20), ("back_definition", 10)):
        moved = step(tool)
        check(f"{tool} to {want}", idle_minutes() == want, moved)
    now = {k: v for k, v in shown()["definition"].items() if v is not False}  # Databricks adds defaults that are off
    check("the definition is as it was", now == first["definition"], now)
    names = [s["state_name"] for s in call("list_snapshots", resource_type="cluster", id=mine)["states"]]
    check("no false outside edit", names == ["initial", "20-min"], names)
    check("it stayed stopped", shown()["state"] == "TERMINATED")

    started = call("start_cluster", cluster_id=mine, **WHY)
    check("start_cluster", started.get("stops_after_idle_minutes") == 10, started)
    wait_for("RUNNING")
    again = call("start_cluster", cluster_id=mine, **WHY)
    check("a second start is an error", again.get("error") == "wrong_state", again)
    for asked in (update(20), step("forward_definition")):
        check("a restart needs a yes", asked.get("would") == "restart", asked)
    check("still running, unchanged", shown()["state"] == "RUNNING" and idle_minutes() == 10)
    moved = step("rollback_definition", state_name="20-min", confirm_restart=True)
    print("     state right after the edit:", shown()["state"])
    check("rollback_definition restarts it", moved.get("restarted") is True and idle_minutes() == 20, moved)
    wait_for("RUNNING")
    restarted = call("restart_cluster", cluster_id=mine, **WHY)
    check("restart_cluster", restarted.get("requested") == "restart", restarted)
    events = call("get_cluster_events", cluster_id=mine)["events"]
    print("     events:", [e["type"] for e in events])
    check("get_cluster_events", {"CREATING", "EDITED", "RUNNING"} <= {e["type"] for e in events}, events)
    check("terminate_cluster", call("terminate_cluster", cluster_id=mine, **WHY).get("requested") == "terminate")


def clean_up() -> None:
    workspace = workspaces.connect(args.workspace)
    for job in workspace.get_all("2.2/jobs/list", ("jobs",), limit=100).get("jobs", []):
        if job["settings"].get("name", "").startswith(PREFIX):
            created.add(str(job["job_id"]))
    for job_id in sorted(created):
        call("delete_job", job_id=job_id, confirm_delete=True, **WHY)
        gone = call("get_job_definition", job_id=job_id).get("error") == "job_not_found"
        check(f"cleaned up {job_id}", gone)


try:
    for part in (cluster,) if args.cluster else (reading, changing, running):
        try:
            part()
        except Exception as exc:  # the other parts still tell something
            check(f"{part.__name__} finished", False, repr(exc))
finally:
    clean_up()
    state_folder.cleanup()
print(f"\n{len(failures)} failed: {failures}" if failures else "\nAll passed")
raise SystemExit(bool(failures))
