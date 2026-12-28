"""
Which workspace a call is for, and the connection to it. Logins are the user's own: the profiles
in ~/.databrickscfg (written by `databricks auth login`) or the DATABRICKS_* variables.
"""

import configparser
import functools
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from databricks.sdk._base_client import _BaseClient
from databricks.sdk.core import ApiClient, Config
from databricks.sdk.errors import NotFound

_ENVIRONMENT = "(environment)"  # the workspace DATABRICKS_HOST names; brackets, so no profile is called that
_SETTINGS = "__settings__"  # the Databricks CLI's own section
_LOGIN = "Log in with `databricks auth login --host <workspace URL>`, or set DATABRICKS_HOST and a token."


class TargetError(Exception):
    """No workspace, or one the user has no login for: the message says what to do."""


def _host(url: str) -> str:
    """https://ADB-1.2.azuredatabricks.net/?o=1 -> adb-1.2.azuredatabricks.net"""
    url = url.strip()
    return urlsplit(url if "://" in url else f"https://{url}").netloc.lower()


def _workspace_id(settings: dict) -> str | None:
    """Several workspaces can share a host; then this tells them apart: the setting, or ?w= or ?o= in the URL."""
    url = settings["host"].strip()
    query = parse_qs(urlsplit(url if "://" in url else f"https://{url}").query)
    return settings.get("workspace_id") or next((query[k][0] for k in ("w", "o") if k in query), None)


def _config_file() -> Path:
    return Path(os.environ.get("DATABRICKS_CONFIG_FILE") or "~/.databrickscfg").expanduser()


def _profiles() -> tuple[dict[str, dict], str]:
    """({profile: its settings}, the default profile) from the config file."""
    # DEFAULT is a profile like the others, as in the CLI: its values don't leak into the rest.
    ini = configparser.ConfigParser(default_section=None, interpolation=None)
    try:
        ini.read(_config_file(), encoding="utf-8")
    except (configparser.Error, UnicodeDecodeError) as exc:
        # Not the error's text: it quotes the line, and the line may hold a token.
        raise TargetError(f"{_config_file()} can't be read ({type(exc).__name__}): fix it first.") from None
    profiles = {name: dict(ini[name]) for name in ini.sections()}
    default = profiles.pop(_SETTINGS, {}).get("default_profile", "").strip() or "DEFAULT"
    # Account logins can't reach jobs.
    profiles = {n: v for n, v in profiles.items() if v.get("host") and not _host(v["host"]).startswith("accounts.")}
    return profiles, os.environ.get("DATABRICKS_CONFIG_PROFILE") or default


def _known() -> tuple[dict[str, dict], str]:
    """Every workspace there is a login for, by name, and which one is the default."""
    profiles, default = _profiles()
    if host := os.environ.get("DATABRICKS_HOST"):  # wins over the file's default, as in the SDK
        shared = os.environ.get("DATABRICKS_WORKSPACE_ID")
        return {**profiles, _ENVIRONMENT: {"host": host, **({"workspace_id": shared} if shared else {})}}, _ENVIRONMENT
    return profiles, default


def list_workspaces() -> dict:
    known, default = _known()
    rows = []
    for name, settings in known.items():
        shared = _workspace_id(settings)
        row = {"workspace": name, "host": _host(settings["host"]), "default": name == default}
        rows.append({**row, **({"workspace_id": shared} if shared else {})})
    return {"workspaces": rows, **({} if rows else {"note": f"No Databricks login found. {_LOGIN}"})}


class Workspace:
    def __init__(self, api: ApiClient, host: str):
        self.host = host
        self._api = api
        self.id = api._cfg.workspace_id

    def get(self, path: str, **query) -> dict:
        return self._do("GET", path, query={k: v for k, v in query.items() if v is not None})

    def post(self, path: str, body: dict) -> dict:
        return self._do("POST", path, body=body)

    def _do(self, method: str, path: str, **request) -> dict:
        # The plain API instead of the SDK's typed one, which drops every field it doesn't know:
        # a restored job would silently lose a setting that is newer than the installed SDK.
        config = self._api._cfg
        headers = {"X-Databricks-Workspace-Id": config.workspace_id} if config.workspace_id else {}
        return self._api.do(method, f"/api/{path}", headers=headers, **request)

    def get_all(self, path: str, lists: tuple[str, ...], **query) -> dict:
        """The answer with every page of its `lists` joined (100 elements a page)."""
        answer = page = self.get(path, **query)
        while token := page.get("next_page_token"):
            page = self.get(path, **query, page_token=token)
            for where, more in ((answer, page), (answer.get("settings", {}), page.get("settings", {}))):
                for key in lists:
                    if more.get(key):
                        where.setdefault(key, []).extend(more[key])
        return answer

    def find(self, path: str, lists: tuple[str, ...] = (), **query) -> dict | None:
        """None only if Databricks says it doesn't exist; any other refusal is raised."""
        try:
            return self.get_all(path, lists, **query)
        except NotFound:
            return None


def connect(name: str | None) -> Workspace:
    """The workspace named by profile or host, else the default one. Only one the user has a
    login for: a URL from a tool argument must never receive their credentials."""
    known, default = _known()
    asked = None
    if name is None:
        name = default
        if name == "DEFAULT" and len(known) == 1:  # nothing was chosen; a chosen one that is missing is an error
            name = next(iter(known))
        if name not in known:
            hint = "Call list_workspaces and ask which one." if known else _LOGIN
            raise TargetError(f"No workspace given and no default is set. {hint}")
    elif name not in known:
        matches = [n for n, v in known.items() if _host(v["host"]) == _host(name)]
        asked = _workspace_id({"host": name})
        if asked and len(matches) > 1:
            matches = [n for n in matches if _workspace_id(known[n]) == asked] or matches
        if len(matches) != 1:
            why = f"has more than one login ({', '.join(matches)}): name one" if matches else "is not one you can use"
            raise TargetError(f"{name!r} {why}. Call list_workspaces to see them. {'' if matches else _LOGIN}".strip())
        name = matches[0]
    settings = known[name]
    workspace = Workspace(_api(name, tuple(sorted(settings.items()))), _host(settings["host"]))
    if asked and workspace.id != asked:
        raise TargetError(f"The login {name} is for workspace {workspace.id or 'unknown'}, not {asked}. {_LOGIN}")
    return workspace


Config.attributes()  # must first be called on Config itself: the SDK caches the list on the class


class _Config(Config):
    def wrap_debug_info(self, message: str) -> str:
        """The SDK adds its settings to errors: paths on this computer, which the model doesn't need."""
        return message


class _ProfileConfig(_Config):
    """Only what the profile says. The SDK lets DATABRICKS_* and ARM_* variables win over a profile,
    which would send the call to another workspace than the one named, or with another login."""

    def _load_from_env(self) -> None:
        pass


def _retryable(err: BaseException, method: str | None = None) -> str | None:
    """The SDK also repeats a POST when the connection drops, but Databricks may have done it already:
    a repeated create would leave two jobs. (429 and 503 are still repeated: nothing was done.)"""
    if method == "POST" and not getattr(err, "_databricks_request_not_sent", False):
        return None
    return _BaseClient._is_retryable(err, method)


@functools.lru_cache(maxsize=32)
def _api(name: str, settings: tuple[tuple[str, str], ...]) -> ApiClient:
    """One client per login; a changed login is a different key."""
    options = {"product": "lakeward", "http_timeout_seconds": 30, "retry_timeout_seconds": 60}
    try:
        if name == _ENVIRONMENT:
            config = _Config(**options)
        else:
            config = _ProfileConfig(**options, profile=name, config_file=str(_config_file()))
    except ValueError as exc:
        raise TargetError(f"Can't log in to {name}: {exc}") from None
    api = ApiClient(config)
    api._api_client._is_retryable = _retryable
    return api


def whoami(workspace: Workspace) -> dict:
    me = workspace.get("2.0/preview/scim/v2/Me")
    return {"user_name": me.get("userName"), "display_name": me.get("displayName")}
