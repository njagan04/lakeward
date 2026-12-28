"""An in-memory Databricks workspace on localhost. The real SDK client talks to it, so a wrong URL,
parameter or login fails here as it would there. Knows the parts of the Jobs API 2.2 and the Clusters API 2.1 the tools use."""

import asyncio
import base64
import copy
import itertools
import json
import os
import re
import tempfile
import threading
import time
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from databricks.sdk.service.compute import ClusterSpec
from databricks.sdk.service.jobs import JobSettings
from mcp.shared.memory import create_connected_server_and_client_session as connect

from lakeward_core import state
from lakeward_databricks.server import app
from lakeward_databricks.tools import workspaces

USER = "someone@example.com"
_PAGE = 100  # elements of each list in one answer of jobs/get and runs/get
# A setting the installed SDK doesn't know yet, but the workspace does.
NEWER_SETTING = "newer_than_the_sdk"


class Refused(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.reply = status, {"error_code": code, "message": message}


def _invalid(message: str) -> Refused:
    return Refused(400, "INVALID_PARAMETER_VALUE", message)


def state_of(result: str, message: str = "") -> dict:
    """The `state` and `status` of a run or task: a result once it ended, else e.g. RUNNING."""
    if result in ("RUNNING", "PENDING", "QUEUED"):
        return {"state": {"life_cycle_state": result, "state_message": message}, "status": {"state": result}}
    codes = {"SUCCESS": "SUCCESS", "FAILED": "RUN_EXECUTION_ERROR"}
    details = {"code": codes.get(result, result), "type": "CLIENT_ERROR", "message": message}
    return {
        "state": {"life_cycle_state": "TERMINATED", "result_state": result, "state_message": message},
        "status": {"state": "TERMINATED", "termination_details": details},
    }


def _failed(task: dict) -> bool:
    return task["state"].get("result_state") not in (None, "SUCCESS", "EXCLUDED")


class FakeDatabricks:
    def __init__(self, token: str = "token-1"):
        self.tokens = {token}
        self.oauth_client = None  # (client_id, secret) of a service principal; its token is "oauth-token"
        self.jobs: dict[int, dict] = {}
        self.runs: dict[int, dict] = {}  # job runs, and the runs of their tasks and iterations
        self.outputs: dict[int, dict] = {}  # by the run_id of a task
        self.clusters: dict[str, dict] = {}
        self.events: dict[str, list[dict]] = {}  # by cluster_id
        self.forbidden: set[int | str] = set()  # ids of what the user may not see
        self.read_only = False  # the user may look, but not change anything
        self.requests: list[tuple[str, str, dict, str | None]] = []  # (method, path, query or body, token)
        self.workspace_id: str | None = "42"  # None: a host that several workspaces share
        self.workspace_ids: set[str | None] = set()  # the id header of those requests
        self.lose = 0  # how many changes to carry out without the answer getting through
        self._idempotent: dict[str, int] = {}
        # Longer than a double holds exactly, as real ids are; never given out twice.
        self._ids = itertools.count(2**53 + 1, 2)
        self._now = itertools.count(int(time.time() * 1000) - 3_600_000, 1000)  # every event a second later
        self._lock = threading.Lock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def handle_request(self):
                data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                path, _, query = self.path.partition("?")
                query = {k: v if v[1:] else v[0] for k, v in urllib.parse.parse_qs(query).items()}
                with fake._lock:
                    status, reply = fake.answer(self.command, path, query, data, self.headers)
                    if fake.lose and self.command == "POST" and status == 200:
                        fake.lose -= 1
                        self.close_connection = True
                        return
                data = json.dumps(reply).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = handle_request

            def log_message(self, *_):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.host = f"127.0.0.1:{self._server.server_port}"
        self.url = f"http://{self.host}"
        threading.Thread(target=self._server.serve_forever, args=(0.01,), daemon=True).start()

    def close(self):
        self._server.shutdown()
        self._server.server_close()

    # What a test puts in, and looks up.

    @property
    def changes(self) -> list[tuple[str, dict]]:
        """(path, body) of every request that changes something."""
        reads = ("clusters/events",)  # a POST, but it changes nothing
        return [(path, body) for method, path, body, _ in self.requests if method == "POST" and path not in reads]

    def add_job(self, settings: dict) -> str:
        job_id = next(self._ids)
        self.jobs[job_id] = {"job_id": job_id, "creator_user_name": USER, "created_time": next(self._now)}
        self.set_job(job_id, settings)
        return str(job_id)

    def set_job(self, job_id: int | str, settings: dict) -> None:
        """Replaces every setting. As the real one: defaults are filled in, unknown fields dropped."""
        known = JobSettings.from_dict(copy.deepcopy(settings)).as_dict()
        if NEWER_SETTING in settings:
            known[NEWER_SETTING] = settings[NEWER_SETTING]
        for task in known.get("tasks", []):
            for key, value in (("run_if", "ALL_SUCCESS"), ("timeout_seconds", 0), ("email_notifications", {})):
                task.setdefault(key, value)
        if "schedule" in known:
            known["schedule"].setdefault("pause_status", "UNPAUSED")
        defaults = {"name": "Untitled", "timeout_seconds": 0, "max_concurrent_runs": 1, "email_notifications": {}}
        job = self.jobs[int(job_id)]
        job["settings"] = {**defaults, **known, "format": "MULTI_TASK"}
        job["run_as_user_name"] = known.get("run_as", {}).get("user_name", job["creator_user_name"])

    def settings(self, job_id: str) -> dict:
        return self.jobs[int(job_id)]["settings"]

    def add_run(self, job_id: str | None = None, result: str = "SUCCESS", tasks: list[dict] = (), **fields) -> str:
        """A run of `job_id`; `tasks` are from task()."""
        run_id, start = next(self._ids), next(self._now)
        self.runs[run_id] = {
            "job_id": int(job_id or next(self._ids)),
            "run_id": run_id,
            "run_name": "nightly",
            "start_time": start,
            "end_time": 0 if result in ("RUNNING", "PENDING", "QUEUED") else start + 500,
            "trigger": "PERIODIC",
            "run_type": "JOB_RUN",
            "run_page_url": f"{self.url}/#job/{run_id}",
            **state_of(result),
            "tasks": list(tasks),
            "repair_history": [{"type": "ORIGINAL", "start_time": start}],
            **fields,
        }
        return str(run_id)

    def task(self, key: str, result: str = "FAILED", attempt: int = 0, message: str = "", **more) -> dict:
        """A task's run. `output` is its answer to get-output, `child` the run its run_job_task started,
        `iterations` the runs of its loop."""
        run_id, start = next(self._ids), next(self._now)
        task = {
            "task_key": key,
            "run_id": run_id,
            "attempt_number": attempt,
            "start_time": start,
            "end_time": start + 500,
            "run_page_url": f"{self.url}/#task/{run_id}",
            **state_of(result, message),
        }
        output = more.get("output", {})
        if "child" in more:
            task["run_job_task"] = {"job_id": next(self._ids)}
            output = {**output, "run_job_output": {"run_id": int(more["child"])}}
        own_run = {**task, "tasks": [task]}
        if "iterations" in more:
            task["for_each_task"] = {"inputs": "[1, 2]", "task": {"task_key": f"{key}_iteration"}}
            own_run["iterations"] = more["iterations"]
        self.runs[run_id] = own_run
        self.outputs[run_id] = output
        return task

    # The API.

    def answer(self, method: str, path: str, query: dict, data: bytes, headers) -> tuple[int, dict]:
        if path == "/.well-known/databricks-config":  # asked by the SDK before it logs in
            return 200, {"oidc_endpoint": f"{self.url}/oidc", "workspace_id": self.workspace_id}
        if path == "/oidc/.well-known/oauth-authorization-server":
            return 200, {"authorization_endpoint": f"{self.url}/oidc/a", "token_endpoint": f"{self.url}/oidc/token"}
        if path == "/oidc/token":
            sent = base64.b64decode(headers.get("Authorization", "").removeprefix("Basic ")).decode()
            if not self.oauth_client or sent != ":".join(self.oauth_client):
                return 401, {"error": "invalid_client"}
            self.tokens.add("oauth-token")
            return 200, {"access_token": "oauth-token", "token_type": "Bearer", "expires_in": 3600}

        token = headers.get("Authorization", "").removeprefix("Bearer ")
        body = json.loads(data) if data else query
        path = re.sub("^/api/2.[0-9]/", "", path)
        self.requests.append((method, path, body, token))
        self.workspace_ids.add(headers.get("X-Databricks-Workspace-Id"))
        try:
            if token not in self.tokens:
                raise Refused(403, "PERMISSION_DENIED", "Invalid access token.")
            if (method, path) == ("GET", "preview/scim/v2/Me"):
                return 200, {"userName": USER, "displayName": "Some One", "active": True}
            name = path.removeprefix("jobs/").replace("/", "_").replace("-", "_")
            handler = getattr(self, f"_{method.lower()}_{name}", None)
            if not path.startswith(("jobs/", "clusters/")) or not handler:
                raise Refused(404, "ENDPOINT_NOT_FOUND", f"No API found for '{method} /{path}'")
            if method == "POST" and self.read_only:
                raise Refused(403, "PERMISSION_DENIED", "User does not have Manage permissions.")
            return 200, copy.deepcopy(handler(**body))
        except Refused as refused:
            return refused.reply

    # Clusters: `spec` is what the user set, the fields around it also hold what Databricks filled in.

    def add_cluster(self, state: str = "TERMINATED", source: str = "UI", **spec) -> str:
        cluster_id = f"0101-120000-{next(self._ids)}"
        self.clusters[cluster_id] = {"cluster_id": cluster_id, "state": state, "cluster_source": source}
        self._set_cluster(cluster_id, spec)
        self.events[cluster_id] = []
        return cluster_id

    def _set_cluster(self, cluster_id: str, spec: dict) -> None:
        spec = {k: v for k, v in spec.items() if k == NEWER_SETTING or k in ClusterSpec.__dataclass_fields__}
        filled_in = {
            "creator_user_name": USER,
            "enable_elastic_disk": True,
            "driver_node_type_id": spec["node_type_id"],
        }
        kept = {k: self.clusters[cluster_id][k] for k in ("cluster_id", "state", "cluster_source")}
        self.clusters[cluster_id] = {**filled_in, **spec, **kept, "spec": spec}

    def _cluster(self, cluster_id: str) -> dict:
        if cluster_id in self.forbidden:
            raise Refused(403, "PERMISSION_DENIED", f"{USER} does not have Attach permissions on {cluster_id}")
        if cluster_id not in self.clusters:
            raise _invalid(f"Cluster {cluster_id} does not exist")
        return self.clusters[cluster_id]

    def _get_clusters_get(self, cluster_id):
        return self._cluster(cluster_id)

    def _get_clusters_list(self, page_size=20, page_token=None, **filters):
        sources = filters.get("filter_by.cluster_sources")
        found = [c for c in self.clusters.values() if not sources or c["cluster_source"] in sources]
        rows = [{k: v for k, v in c.items() if k != "spec"} for c in found]
        return self._rows("clusters", rows, page_size, 100, page_token)

    def _post_clusters_events(self, cluster_id, order="DESC", page_size=50, page_token=None):
        self._cluster(cluster_id)
        rows = sorted(self.events[cluster_id], key=lambda e: e["timestamp"], reverse=order == "DESC")
        return {"next_page_token": "", **self._rows("events", rows, page_size, 500, page_token)}

    def _post_clusters_edit(self, cluster_id, **spec):
        cluster = self._cluster(cluster_id)
        if cluster["state"] not in ("RUNNING", "TERMINATED"):
            raise Refused(400, "INVALID_STATE", f"Cluster {cluster_id} is in unexpected state {cluster['state']}.")
        self._set_cluster(cluster_id, {"apply_policy_default_values": False, **spec})  # a real workspace adds it
        if cluster["state"] == "RUNNING":
            self.clusters[cluster_id]["state"] = "RESTARTING"
        return {}

    def _post_clusters_start(self, cluster_id):
        self._cluster(cluster_id)["state"] = "PENDING"
        return {}

    def _post_clusters_restart(self, cluster_id):
        self._cluster(cluster_id)["state"] = "RESTARTING"
        return {}

    def _post_clusters_delete(self, cluster_id):
        self._cluster(cluster_id)["state"] = "TERMINATING"
        return {}

    def _job(self, job_id) -> dict:
        if int(job_id) in self.forbidden:
            text = f"User {USER} does not have View or Admin or Manage Run or Owner permissions on job {job_id}"
            raise Refused(403, "PERMISSION_DENIED", text)
        if int(job_id) not in self.jobs:
            raise _invalid(f"Job {job_id} does not exist.")
        return self.jobs[int(job_id)]

    def _run(self, run_id) -> dict:
        if int(run_id) in self.forbidden:
            raise Refused(403, "PERMISSION_DENIED", f"User {USER} does not have View permissions on run {run_id}")
        if int(run_id) not in self.runs:
            raise _invalid(f"Run {run_id} does not exist.")
        return self.runs[int(run_id)]

    @staticmethod
    def _elements(whole: dict, lists: tuple[str, ...], page_token: str | None) -> tuple[dict, dict]:
        """One page of every list in `whole`, and where the next one starts, if there is one."""
        start = int((page_token or "elements-0").removeprefix("elements-"))
        page = {k: v for k, v in whole.items() if k not in lists}
        page |= {k: whole[k][start : start + _PAGE] for k in lists if whole.get(k, [])[start:]}
        more = any(len(whole.get(k, [])) > start + _PAGE for k in lists)
        return page, {"next_page_token": f"elements-{start + _PAGE}"} if more else {}

    @staticmethod
    def _rows(key: str, rows: list[dict], limit, most: int, page_token: str | None) -> dict:
        limit, start = int(limit), int((page_token or "row-0").removeprefix("row-"))
        if not 0 < limit <= most:
            raise _invalid(f"Limit must be between 1 and {most}: {limit}")
        more = len(rows) > start + limit
        page = {key: rows[start : start + limit]} if rows[start:] else {}  # no empty lists
        return {**page, "has_more": more, **({"next_page_token": f"row-{start + limit}"} if more else {})}

    def _get_get(self, job_id, page_token=None):
        job = self._job(job_id)
        lists = ("tasks", "job_clusters", "parameters", "environments")
        settings, following = self._elements(job["settings"], lists, page_token)
        return {**job, "settings": settings, **following}

    def _get_list(self, limit=20, name=None, page_token=None):
        found = [j for j in reversed(self.jobs.values()) if j["job_id"] not in self.forbidden]
        if name:
            found = [j for j in found if j["settings"]["name"].lower() == name.lower()]
        left_out = ("tasks", "job_clusters", "environments", "parameters")  # without expand_tasks
        rows = [{**j, "settings": {k: v for k, v in j["settings"].items() if k not in left_out}} for j in found]
        return self._rows("jobs", rows, limit, 100, page_token)

    def _post_create(self, **settings):
        if not settings.get("tasks"):
            raise _invalid("One of job_type or tasks must be specified.")
        return {"job_id": int(self.add_job(settings))}

    def _post_reset(self, job_id, new_settings):
        self._job(job_id)
        self.set_job(job_id, new_settings)
        return {}

    def _post_delete(self, job_id):
        self._job(job_id)
        del self.jobs[job_id]
        return {}

    def _post_run_now(self, job_id, idempotency_token=None, job_parameters=None):
        job = self._job(job_id)
        if idempotency_token not in self._idempotent:
            defined = {p["name"]: p["default"] for p in job["settings"].get("parameters", [])}
            parameters = [
                {"name": n, "default": defined.get(n, ""), "value": v}
                for n, v in {**defined, **(job_parameters or {})}.items()
            ]
            run_id = int(self.add_run(str(job_id), "RUNNING", job_parameters=parameters, trigger="ONE_TIME"))
            if not idempotency_token:
                return {"run_id": run_id, "number_in_job": run_id}
            self._idempotent[idempotency_token] = run_id
        run_id = self._idempotent[idempotency_token]
        return {"run_id": run_id, "number_in_job": run_id}

    def _get_runs_list(
        self, limit=20, job_id=None, active_only=None, completed_only=None, start_time_from=0, page_token=None
    ):
        if active_only == completed_only == "true":
            raise _invalid("active_only and completed_only cannot both be true.")
        rows = []
        for run in self.runs.values():
            ended = "result_state" in run["state"]
            wrong_job = job_id and run.get("job_id") != int(job_id)
            if run.get("run_type") != "JOB_RUN" or wrong_job or run["start_time"] < int(start_time_from):
                continue
            if (active_only == "true" and ended) or (completed_only == "true" and not ended):
                continue
            rows.append({k: v for k, v in run.items() if k not in ("tasks", "repair_history")})
        rows.sort(key=lambda r: -r["start_time"])
        return self._rows("runs", rows, limit, 24, page_token)  # "less than 25"

    def _get_runs_get(self, run_id, include_history=None, page_token=None):
        run = dict(self._run(run_id))
        if include_history != "true":
            run.pop("repair_history", None)
        lists = ("tasks", "job_clusters", "job_parameters", "repair_history")
        if "iterations" in run:  # a loop: every page has its one task
            lists = ("iterations",)
        run, following = self._elements(run, lists, page_token)
        return {**run, **following}

    def _get_runs_get_output(self, run_id):
        run = self._run(run_id)
        if int(run_id) not in self.outputs:
            text = "Retrieving the output of runs with multiple tasks is not supported. Please retrieve the output of "
            raise _invalid(text + "each individual task run instead.")
        metadata = {k: v for k, v in run.items() if k not in ("tasks", "iterations")}
        return {"metadata": metadata, **self.outputs[int(run_id)]}

    def _post_runs_cancel(self, run_id):
        self._run(run_id).update(state_of("CANCELED"))
        return {}

    def _post_runs_repair(
        self, run_id, rerun_all_failed_tasks=False, rerun_dependent_tasks=False, latest_repair_id=None
    ):
        run = self._run(run_id)
        if "result_state" not in run["state"]:
            raise _invalid(f"Run {run_id} is still active.")
        if latest_repair_id != run["repair_history"][-1].get("id"):
            raise _invalid("The latest_repair_id does not match the latest repair of the run.")
        last = {t["task_key"]: t for t in run["tasks"]}
        again = [self.task(k, "RUNNING", t["attempt_number"] + 1) for k, t in last.items() if _failed(t)]
        run["tasks"] = run["tasks"] + again
        run.update(state_of("RUNNING"))
        repair = {"type": "REPAIR", "id": next(self._ids), "start_time": next(self._now)}
        run["repair_history"].append(repair)
        return {"repair_id": repair["id"]}


class DatabricksTest(unittest.IsolatedAsyncioTestCase):
    """A workspace, `self.fake`, that the one profile of a temporary config file logs in to."""

    maxDiff = None

    def setUp(self):
        self.fake = self.another_workspace("token-1")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = Path(tmp.name) / "databrickscfg"
        ours = {k: v for k, v in os.environ.items() if not k.upper().startswith(("DATABRICKS_", "ARM_"))}
        ours["DATABRICKS_CONFIG_FILE"] = str(self.config)
        workspaces._api.cache_clear()
        self.addCleanup(workspaces._api.cache_clear)
        app.select_tools(read_only=False)
        self.addCleanup(app.select_tools, app.read_only())
        for patcher in (
            mock.patch.dict(os.environ, ours, clear=True),
            mock.patch.object(state, "DIR", Path(tmp.name) / "state"),
            mock.patch("databricks.sdk.clock.RealClock.sleep"),  # the SDK's wait before it tries again
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.profiles(DEFAULT={"host": self.fake.url, "token": "token-1"})

    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)  # unittest turns it on: twice as slow, and noisy

    def another_workspace(self, token: str) -> FakeDatabricks:
        fake = FakeDatabricks(token)
        self.addCleanup(fake.close)
        return fake

    def profiles(self, **sections: dict) -> None:
        lines = [f"[{n}]\n" + "".join(f"{k} = {v}\n" for k, v in values.items()) for n, values in sections.items()]
        self.config.write_text("\n".join(lines), encoding="utf-8")

    async def ask(self, tool: str, **arguments) -> tuple[bool, str]:
        """(refused, text) of the answer a client gets, over the real protocol."""
        app.server._tool_cache.clear()
        async with connect(app.server) as session:
            result = await asyncio.wait_for(session.call_tool(tool, arguments), 20)
        return result.isError, result.content[0].text

    async def call(self, tool: str, **arguments) -> dict:
        refused, text = await self.ask(tool, **arguments)
        self.assertFalse(refused, f"{tool}: {text}")
        return json.loads(text)

    async def refused(self, tool: str, **arguments) -> dict:
        """The answer of a tool that says no by itself: an error, or a question for the human."""
        refused, text = await self.ask(tool, **arguments)
        self.assertTrue(refused, f"{tool}: {text}")
        return json.loads(text)

    def assertPart(self, expected: dict, result: dict):
        self.assertEqual(expected, {k: result.get(k) for k in expected})
