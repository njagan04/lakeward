"""The audit log must never hold a secret, whatever a tool was called with."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mcp_adf import audit

ARGS = {
    "factory_name": "f1",
    "linked_service_name": "sql",
    "reason": "rotate host",
    "definition": {
        "type": "AzureSqlDatabase",
        "typeProperties": {
            "connectionString": "Server=tcp:x;User ID=u;Password=Hunter2;",
            "password": {"type": "SecureString", "value": "Hunter2"},
            "servicePrincipalKey": {"type": "AzureKeyVaultSecret", "secretName": "spkey"},
            "server": "x.database.windows.net",
        },
    },
}


class AuditRedactionTest(unittest.TestCase):
    def test_secrets_never_reach_disk(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(audit, "_LOG_DIR", Path(tmp)):
            audit.log_call(
                "update_linked_service_definition",
                ARGS,
                mutating=True,
                duration_ms=1.0,
                result={"definition": ARGS["definition"], "saved_state_name": "s1"},
            )
            text = next(Path(tmp).rglob("audit.jsonl")).read_text(encoding="utf-8")
        self.assertNotIn("Hunter2", text)
        entry = json.loads(text)
        self.assertTrue(entry["arguments"]["definition"].startswith("sha256:"))  # fingerprint, not content
        self.assertEqual(entry["arguments"]["reason"], "rotate host")
        self.assertEqual(entry["result"], {"saved_state_name": "s1"})  # outcome only

    def test_fingerprint_does_not_depend_on_secrets(self):
        a = {"global_parameter_name": "db_password", "definition": {"type": "String", "value": "pw1"}}
        b = {"global_parameter_name": "db_password", "definition": {"type": "String", "value": "pw2"}}
        self.assertEqual(audit._arguments(a), audit._arguments(b))

    def test_same_definition_same_fingerprint(self):
        self.assertEqual(
            audit._arguments({"definition": {"a": 1, "b": 2}}), audit._arguments({"definition": {"b": 2, "a": 1}})
        )

    def test_secrets_inside_strings_are_scrubbed(self):
        text = audit.redact(
            {
                "message": "Login failed: Server=tcp:x;User ID=u;Password=Hunter2;Encrypt=true",
                "url": "https://acct.blob.core.windows.net/c?sv=2024&sig=AbC%2Fxyz&se=1",
                "header": "Bearer eyJhbGciOi.payload.sig",
                "proxy": "https://user:Hunter2@proxy.local:8080",
            }
        )
        self.assertNotIn("Hunter2", str(text))
        self.assertNotIn("AbC", text["url"])
        self.assertNotIn("eyJhbGciOi", text["header"])
        self.assertIn("Encrypt=true", text["message"])  # the rest of the text is kept

    def test_quoted_spaced_and_prefixed_forms(self):
        for text in (
            "client_secret=Hunter2",
            'db_password = "Hunter2"',
            "api-key: 'Hunter2'",
            '{"token": "Hunter2"}',
            "AccountKey=Hunter2;EndpointSuffix=core",
        ):
            self.assertNotIn("Hunter2", audit.redact(text), text)

    def test_url_logins_of_every_shape(self):
        for url in ("redis://:Hunter2@cache:6379", "https://Hunter2@host/x", "https://user:p@Hunter2@host/x"):
            self.assertNotIn("Hunter2", audit.redact(url), url)
        self.assertEqual(audit.redact("https://host/path?a=b"), "https://host/path?a=b")

    def test_value_of_a_secret_named_parameter(self):
        args = {"global_parameter_name": "db_password", "definition": {"type": "String", "value": "Hunter2"}}
        self.assertNotIn("Hunter2", str(audit.redact(args)))
        plain = {"global_parameter_name": "env", "definition": {"type": "String", "value": "prod"}}
        self.assertEqual(audit.redact(plain), plain)

    def test_securestring_keeps_only_its_type(self):
        self.assertEqual(
            audit.redact({"type": "securestring", "value": "a", "defaultValue": "b"}),
            {"type": "securestring", "value": audit.REDACTED, "defaultValue": audit.REDACTED},
        )

    def test_errors_keep_only_type_and_code_and_read_results_not_logged(self):
        error = RuntimeError("AccountKey=Hunter2 rejected")
        error.status_code = 403
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(audit, "_LOG_DIR", Path(tmp)):
            audit.log_call("rerun_pipeline", {}, mutating=True, duration_ms=1.0, error=error)
            audit.log_call("get_activity_run_io", {}, mutating=False, duration_ms=1.0, result={"output": "rows: 42"})
            lines = next(Path(tmp).rglob("audit.jsonl")).read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(lines[0])["error"], {"type": "RuntimeError", "status": 403})
        self.assertNotIn("result", json.loads(lines[1]))

    def test_caller_dict_is_not_changed(self):
        audit.redact(ARGS)
        self.assertEqual(ARGS["definition"]["typeProperties"]["password"]["value"], "Hunter2")


if __name__ == "__main__":
    unittest.main()
