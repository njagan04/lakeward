"""An in-memory Databricks workspace on localhost. The real SDK client talks to it, so a wrong URL,
parameter or login fails here as it would there. Knows the parts of the Jobs API 2.2 the tools use."""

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

from mcp.shared.memory import create_connected_server_and_client_session as connect

from lakeward_core import state
from lakeward_databricks.server import app
from lakeward_databricks.tools import workspaces

USER = "someone@example.com"


class Refused(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.reply = status, {"error_code": code, "message": message}


class FakeDatabricks:
    def __init__(self, token: str = "token-1"):
        self.tokens = {token}
        self.oauth_client = None  # (client_id, secret) of a service principal; its token is "oauth-token"
        self.jobs: dict[int, dict] = {}
        self.runs: dict[int, dict] = {}  # job runs, and the runs of their tasks and iterations
        self.outputs: dict[int, dict] = {}  # by the run_id of a task
        self.forbidden: set[int] = set()  # ids of jobs and runs the user may not see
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
                query = dict(urllib.parse.parse_qsl(query))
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
        return [
            (path, body) for method, path, body, _ in self.requests if path.startswith("jobs/") and method == "POST"
        ]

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
            if not path.startswith("jobs/") or not handler:
                raise Refused(404, "ENDPOINT_NOT_FOUND", f"No API found for '{method} /{path}'")
            if method == "POST" and self.read_only:
                raise Refused(403, "PERMISSION_DENIED", "User does not have Manage permissions.")
            return 200, copy.deepcopy(handler(**body))
        except Refused as refused:
            return refused.reply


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
