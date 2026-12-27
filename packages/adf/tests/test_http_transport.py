"""HTTP mode: nothing without the bearer token, a working MCP session with it."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from starlette.testclient import TestClient

from lakeward_adf import audit, http_transport
from lakeward_adf.server import server

TOKEN = "t" * 40
INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}},
}
HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
AUTH = {**HEADERS, "Authorization": f"Bearer {TOKEN}"}


def client(extra_hosts=(), base_url="http://127.0.0.1:8765"):
    security = http_transport.security_settings(8765, list(extra_hosts))
    return TestClient(http_transport.build_app(server, TOKEN, security), base_url=base_url)


class AuthTest(unittest.TestCase):
    def test_no_token_is_rejected(self):
        with client() as c:
            self.assertEqual(c.post("/mcp", json=INIT, headers=HEADERS).status_code, 401)

    def test_wrong_token_is_rejected(self):
        with client() as c:
            with self.assertLogs(http_transport.logger, "WARNING") as logged:
                r = c.post("/mcp", json=INIT, headers={**HEADERS, "Authorization": "Bearer " + "x" * 40})
            self.assertEqual(r.status_code, 401)
            self.assertIn("testclient", logged.output[0])  # who tried
            self.assertNotIn("xxx", logged.output[0])  # never what they sent

    def test_right_token_opens_an_mcp_session(self):
        with client() as c:
            r = c.post("/mcp", json=INIT, headers=AUTH)
            self.assertEqual(r.status_code, 200)
            self.assertIn('"name":"adf"', r.text.replace(" ", ""))


class HostTest(unittest.TestCase):
    def test_unknown_host_is_rejected(self):  # DNS rebinding: a page on evil.example pointed at 127.0.0.1
        with client() as c:
            self.assertEqual(c.post("/mcp", json=INIT, headers={**AUTH, "Host": "evil.example"}).status_code, 421)

    def test_foreign_browser_origin_is_rejected(self):
        with client() as c:
            r = c.post("/mcp", json=INIT, headers={**AUTH, "Origin": "https://evil.example"})
            self.assertEqual(r.status_code, 403)

    def test_published_name_is_accepted(self):
        with client(extra_hosts=["mcp.example.com"], base_url="https://mcp.example.com") as c:
            self.assertEqual(c.post("/mcp", json=INIT, headers=AUTH).status_code, 200)

    def test_plain_http_off_the_machine_refuses_to_start(self):
        with self.assertRaises(SystemExit):
            http_transport.check_bind("0.0.0.0", behind_tls_proxy=False)
        http_transport.check_bind("0.0.0.0", behind_tls_proxy=True)
        http_transport.check_bind("::1", behind_tls_proxy=False)
        http_transport.check_bind("localhost", behind_tls_proxy=False)


class AuditTest(unittest.TestCase):
    def test_audit_records_the_caller_address(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(audit, "_LOG_DIR", Path(tmp)), client() as c:
            r = c.post("/mcp", json=INIT, headers=AUTH)
            session = {**AUTH, "mcp-session-id": r.headers["mcp-session-id"], "mcp-protocol-version": "2025-06-18"}
            c.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=session)
            call = {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "list_pipelines", "arguments": {}},
            }
            self.assertEqual(c.post("/mcp", json=call, headers=session).status_code, 200)
            entry = json.loads(next(Path(tmp).rglob("audit.jsonl")).read_text(encoding="utf-8"))
        self.assertEqual((entry["tool"], entry["client"]), ("list_pipelines", "testclient"))


class TokenTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        patcher = mock.patch.dict(os.environ, {}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop(http_transport.TOKEN_ENV, None)

    def test_token_is_created_once_and_reused(self):
        first, created = http_transport.load_or_create_token(self.state)
        again, created_again = http_transport.load_or_create_token(self.state)
        self.assertEqual(first, again)
        self.assertEqual(created, self.state / "http-token")
        self.assertIsNone(created_again)
        self.assertGreaterEqual(len(first), 32)

    def test_only_the_current_user_can_open_the_token_file(self):
        _, path = http_transport.load_or_create_token(self.state)
        if os.name != "nt":
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            return
        system32 = Path(os.environ["SystemRoot"]) / "System32"
        me = subprocess.run([system32 / "whoami.exe"], capture_output=True, text=True, check=True).stdout.strip()
        acl = subprocess.run([system32 / "icacls.exe", path], capture_output=True, text=True, check=True).stdout
        # One entry per line after the path, then a blank line and a summary.
        entries = [e.strip().lower() for e in acl.replace(str(path), "", 1).split("\n\n")[0].splitlines()]
        self.assertEqual(entries, [f"{me}:(F)".lower()])

    def refused(self, why="another user"):
        with self.assertRaisesRegex(SystemExit, why):
            http_transport.load_or_create_token(self.state)
        self.assertEqual([p.name for p in self.state.iterdir()], ["http-token"])  # nothing left behind

    def test_a_token_file_others_can_read_is_refused(self):
        _, path = http_transport.load_or_create_token(self.state)
        if os.name == "nt":
            icacls = Path(os.environ["SystemRoot"]) / "System32" / "icacls.exe"
            everyone = "*S-1-1-0:R"
            subprocess.run([icacls, path, "/grant", everyone], capture_output=True, check=True)
        else:
            path.chmod(0o640)
        self.refused()

    def test_a_token_file_someone_else_put_there_is_refused(self):
        _, path = http_transport.load_or_create_token(self.state)
        if os.name == "nt":
            real = http_transport._windows_security
            planted = lambda p: ("O:S-1-5-21-1", real(p)[1]) if p == path else real(p)  # noqa: E731
            patch = mock.patch.object(http_transport, "_windows_security", planted)
        else:
            patch = mock.patch.object(os, "getuid", return_value=os.getuid() + 1)
        with patch:
            self.refused()

    def test_token_from_environment(self):
        os.environ[http_transport.TOKEN_ENV] = TOKEN
        self.assertEqual(http_transport.load_or_create_token(self.state), (TOKEN, None))

    def test_empty_or_short_token_file_refuses_to_start(self):
        _, path = http_transport.load_or_create_token(self.state)
        for content in ("", "   ", "short"):
            path.write_text(content, encoding="utf-8")  # keeps the file's permissions
            with self.subTest(content):
                self.refused(why="at least 32 characters")

    def test_auth_never_accepts_an_empty_token(self):
        with self.assertRaises(ValueError):
            http_transport.BearerAuth(app=None, token="")

    def test_refuses_to_start_if_the_file_cannot_be_restricted(self):
        with mock.patch.object(http_transport, "_owner_only", return_value=False), self.assertRaises(SystemExit):
            http_transport.load_or_create_token(self.state)
        self.assertEqual(list(self.state.iterdir()), [])  # no token written anywhere

    def test_no_temporary_files_left(self):
        http_transport.load_or_create_token(self.state)
        self.assertEqual([p.name for p in self.state.iterdir()], ["http-token"])

    def test_short_token_refuses_to_start(self):
        os.environ[http_transport.TOKEN_ENV] = "short"
        with self.assertRaises(SystemExit):
            http_transport.load_or_create_token(self.state)


if __name__ == "__main__":
    unittest.main()
