import hashlib
import json
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

# Runtime state (audit logs, rollback snapshots) lives outside the package so it survives
# reinstalls and works from site-packages. Override with ADF_MCP_HOME.
STATE_DIR = Path(os.environ.get("ADF_MCP_HOME") or Path.home() / ".lakeward" / "adf")
_LOG_DIR = STATE_DIR / "_logs"
SNAPSHOT_DIR = STATE_DIR / "_snapshot"

# Keys whose values are secrets in ADF definitions (linked services, credentials) or in
# tool arguments. Matched case-insensitively anywhere in the key name.
_SECRET_KEY = re.compile(
    r"password|passwd|pwd|secret|token|connectionstring|accountkey|accesskey|apikey|"
    r"privatekey|sharedaccess|sasuri|serviceprincipalkey|credential|authorization|signature|cookie",
    re.IGNORECASE,
)
# Secrets inside free text: connection-string parts, SAS signatures, bearer tokens and
# user:password@ in URLs, e.g. in an error message or a non-secret field.
_SECRET_TEXT = [
    # key=value / key: value, any prefix (client_secret, db_password), quoted or not
    (
        re.compile(
            r"""(?i)([\w-]*(?:password|passwd|pwd|accountkey|accesskey|api[_-]?key|secret|token|sig)"""
            r"""["']?\s*[=:]\s*)("[^"]*"|'[^']*'|[^;&\s"',}]+)"""
        ),
        r"\1[REDACTED]",
    ),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer [REDACTED]"),
    # everything before the last @ of a URL's authority: user:pass@, :pass@, token@
    (re.compile(r"""(?i)(\b[a-z][a-z0-9+.-]*://)[^/\s?#"']+@"""), r"\1[REDACTED]@"),
]
# A field that names a secret makes the value next to it secret too, e.g. a global
# parameter called db_password: {"name": "db_password", "value": ...}.
_NAME_KEYS = ("name", "global_parameter_name", "parameter_name")
_VALUE_KEYS = ("value", "defaultValue")
REDACTED = "[REDACTED]"


def restrict_state() -> None:
    """Only the user running the server may open its log and history: a definition can hold
    sensitive values. Folders from earlier versions are restricted too. The state folder itself
    is left alone, because ADF_MCP_HOME may name one that is used for other things as well. On
    Windows the modes do nothing; the default place, the user's profile, is private there."""
    for folder in (_LOG_DIR, SNAPSHOT_DIR):
        try:
            folder.mkdir(parents=True, exist_ok=True)
            folder.chmod(0o700)
        except OSError as exc:  # e.g. a read-only disk: reading a factory must still work
            print(f"lakeward-adf: couldn't restrict {folder} to its owner: {exc}", file=sys.stderr)


def _scrub(text: str) -> str:
    for pattern, replacement in _SECRET_TEXT:
        text = pattern.sub(replacement, text)
    return text


def redact(value, _named_secret: bool = False):
    """Copy of `value` with secrets replaced: any key that names a secret, the value of a
    field whose name says it is secret, every field of an ADF SecureString except its type,
    and secrets embedded in strings. Never logs a secret."""
    if isinstance(value, dict):
        if str(value.get("type", "")).lower() == "securestring":
            return {k: (v if k == "type" else REDACTED) for k, v in value.items()}
        named = _named_secret or any(isinstance(value.get(n), str) and _SECRET_KEY.search(value[n]) for n in _NAME_KEYS)
        return {
            k: REDACTED
            if v not in (None, "") and (_SECRET_KEY.search(str(k)) or (named and k in _VALUE_KEYS))
            else redact(v, named)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact(v, _named_secret) for v in value]
    if isinstance(value, str):
        return _scrub(value)
    return value


def _fingerprint(value) -> str:
    """Hash of an already redacted definition: tells calls with the same definition apart
    from different ones, without being reversible to any secret."""
    return "sha256:" + hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:16]


def _arguments(arguments: dict) -> dict:
    # Redact first, then fingerprint: a plain hash of a definition holding a short secret
    # (a global parameter password) could be brute-forced, so no secret feeds the hash.
    safe = redact(arguments)
    return {k: (_fingerprint(v) if k == "definition" and v is not None else v) for k, v in safe.items()}


def _outcome(result) -> dict | None:
    """Plain top-level fields of a tool result (names, flags, state name, etag, error code):
    nested data such as definitions or run payloads is dropped."""
    if not isinstance(result, dict):
        return None
    return redact({k: v for k, v in result.items() if isinstance(v, (str, int, float, bool)) or v is None})


def _error(error: BaseException) -> dict:
    code = getattr(error, "error_code", None) or getattr(getattr(error, "error", None), "code", None)
    status = getattr(error, "status_code", None)
    return {k: v for k, v in (("type", type(error).__name__), ("code", code), ("status", status)) if v is not None}


def log_call(
    name: str,
    arguments: dict,
    *,
    mutating: bool,
    duration_ms: float,
    result: dict | None = None,
    error: BaseException | None = None,
    blocked: bool = False,
    requires_confirmation: bool = False,
    client: str | None = None,
) -> None:
    """Appends one audit entry to _logs/<YYYY-MM-DD>/audit.jsonl.

    The log records what was done, not the data it was done with: a `definition` argument
    is kept only as a fingerprint (the content itself is in the snapshot taken by the tool),
    a write's result only as its plain outcome fields, and an exception only as its type and
    code. What remains is still redacted, as a second layer.

    `blocked`/`requires_confirmation` distinguish a tool call that returned an
    {"error": ...} or {"requires_confirmation": ...} dict (no raised exception, but
    also not a genuine success — e.g. a rejected miscased-field write, or the
    pre-delete rollback confirmation gate) from an actual successful mutation.
    """
    now = datetime.now(UTC)
    day_dir = _LOG_DIR / now.strftime("%Y-%m-%d")
    day_dir.mkdir(parents=True, exist_ok=True)

    entry = {
        "timestamp": now.isoformat(),
        "tool": name,
        "mutating": mutating,
        "arguments": _arguments(arguments),
        "duration_ms": round(duration_ms, 1),
    }
    if client:  # HTTP mode: which address made the call
        entry["client"] = client
    if error is not None:
        entry["error"] = _error(error)
    else:
        # Results of read-only tools (run output, activity input/output, definitions) are
        # data, not changes: the log records that they were read, not their content.
        if mutating:
            entry["result"] = _outcome(result)
        if blocked:
            entry["blocked"] = True
        if requires_confirmation:
            entry["requires_confirmation"] = True

    with (day_dir / "audit.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")
