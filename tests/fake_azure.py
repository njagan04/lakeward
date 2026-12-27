"""An in-memory Data Factory on localhost. The real Azure SDK talks to it, so a wrong URL, body
or etag fails here as it would against Azure. Knows one factory, and only what the tools use."""

import json
import re
import threading
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SUBSCRIPTION = "00000000-0000-0000-0000-000000000001"
TARGET = {"subscription_id": SUBSCRIPTION, "resource_group": "rg", "factory_name": "f1x"}
_FACTORIES = f"/subscriptions/{SUBSCRIPTION}/providers/Microsoft.DataFactory/factories"
_FACTORY = f"/subscriptions/{SUBSCRIPTION}/resourceGroups/rg/providers/Microsoft.DataFactory/factories/f1x"
_KINDS = "pipelines|datasets|dataflows|linkedservices|triggers|globalParameters|integrationRuntimes"


class FakeAzure:
    def __init__(self):
        self.resources: dict[tuple[str, str], dict] = {}  # (kind, name) -> {"properties", "etag"}
        self.pipeline_runs: list[dict] = []
        self.activity_runs: dict[str, list[dict]] = {}  # by pipeline run id
        self.trigger_runs: list[dict] = []
        self.factory: dict = {"name": "f1x", "id": _FACTORY, "location": "test", "properties": {}}
        self.requests: list[tuple[str, str]] = []  # (method, path) of every request
        self.drop = 0  # how many requests to cut off without an answer
        self.actions: list[tuple[str, object]] = []  # every POST that changes something: (path, body)
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def handle_request(self):
                size = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(size)) if size else None
                path, _, query = self.path.partition("?")
                query = {k: v for k, v in urllib.parse.parse_qsl(query) if k != "api-version"}
                fake.requests.append((self.command, path))
                if fake.drop:
                    fake.drop -= 1
                    self.close_connection = True
                    return
                status, reply = fake.answer(self.command, path, body, self.headers, query)
                data = json.dumps(reply).encode() if reply is not None else b""
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_PUT = do_POST = do_DELETE = handle_request

            def log_message(self, *_):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}"
        threading.Thread(target=self._server.serve_forever, args=(0.01,), daemon=True).start()

    def close(self):
        self._server.shutdown()
        self._server.server_close()

    def put(self, kind: str, name: str, properties: dict) -> dict:
        self.resources[kind, name] = {"properties": properties, "etag": f'"{uuid.uuid4()}"'}
        return self._resource(kind, name)

    def _resource(self, kind: str, name: str) -> dict:
        return {"name": name, "id": f"{_FACTORY}/{kind}/{name}", **self.resources[kind, name]}

    def answer(self, method: str, path: str, body, headers, query: dict) -> tuple[int, dict | None]:
        if (method, path) == ("GET", "/subscriptions"):  # in two pages
            if "page" in query:
                return 200, {"value": [{"subscriptionId": SUBSCRIPTION, "state": "Enabled"}]}
            off = {"subscriptionId": "off", "state": "Disabled"}
            return 200, {"value": [off], "nextLink": f"{self.url}/subscriptions?page=2"}
        if (method, path) == ("GET", _FACTORIES):
            return 200, {"value": [self.factory]}
        if (method, path) == ("GET", _FACTORY):
            return 200, self.factory
        if not path.startswith(_FACTORY + "/"):
            return _error(404, "ResourceGroupNotFound")
        path = path.removeprefix(_FACTORY + "/")
        if method == "GET" and (m := re.fullmatch(f"({_KINDS})", path)):
            return 200, {"value": [self._resource(k, n) for k, n in self.resources if k == m[1]]}
        if m := re.fullmatch(f"({_KINDS})/([^/]+)", path):
            return self._crud(method, m[1], m[2], body, headers)
        if method == "GET" and (m := re.fullmatch("pipelineruns/([^/]+)", path)):
            return 200, next(r for r in self.pipeline_runs if r["runId"] == m[1])
        if method == "POST":
            return self._post(path, body, query)
        return _error(404, "UnknownPath")

    def _crud(self, method, kind, name, body, headers):
        found = self.resources.get((kind, name))
        if (wanted := headers.get("If-Match")) and (not found or found["etag"] != wanted):
            return _error(412, "PreconditionFailed")
        if headers.get("If-None-Match") == "*" and found:
            return _error(412, "PreconditionFailed")
        if method == "PUT":
            return 200, self.put(kind, name, body["properties"])
        if not found:
            return _error(404, "NotFound")
        if method == "DELETE":
            del self.resources[kind, name]
            return 200, None
        return 200, self._resource(kind, name)

    def _post(self, path, body, query):
        self.last_query = body
        if path == "queryPipelineRuns":
            return 200, _query(self.pipeline_runs, body, PipelineName="pipelineName")
        if path == "queryTriggerRuns":
            return 200, _query(self.trigger_runs, body, TriggerName="triggerName")
        if m := re.fullmatch("pipelineruns/([^/]+)/queryActivityruns", path):
            return 200, _query(self.activity_runs.get(m[1], []), body)
        if m := re.fullmatch("integrationRuntimes/([^/]+)/getStatus", path):
            return 200, {"name": m[1], **self.resources["integrationRuntimes", m[1]]}
        self.actions.append((path, query or body))
        if re.fullmatch("pipelines/[^/]+/createRun", path):
            return 200, {"runId": "new-run"}
        if m := re.fullmatch("triggers/([^/]+)/(start|stop)", path):
            state = {"start": "Started", "stop": "Stopped"}[m[2]]
            self.resources["triggers", m[1]]["properties"]["runtimeState"] = state
            return 200, None
        if m := re.fullmatch("integrationRuntimes/([^/]+)/(start|stop)", path):
            state = {"start": "Starting", "stop": "Stopping"}[m[2]]
            self.resources["integrationRuntimes", m[1]]["properties"]["state"] = state
            return 202, None
        if re.fullmatch("pipelineruns/[^/]+/cancel|triggers/[^/]+/triggerRuns/[^/]+/(rerun|cancel)", path):
            return 200, None
        return _error(404, "UnknownPath")


def _query(runs, body, **fields):
    fields["Status"] = "status"
    for f in body.get("filters") or []:
        assert f["operator"] == "Equals", f
        runs = [r for r in runs if r[fields[f["operand"]]] in f["values"]]
    return {"value": runs}


def _error(status: int, code: str) -> tuple[int, dict]:
    return status, {"error": {"code": code, "message": code}}
