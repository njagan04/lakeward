"""Factory discovery and per-call target resolution (subscription, resource group, factory)."""

import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from pathlib import Path

from azure.core import PipelineClient
from azure.core.exceptions import HttpResponseError
from azure.core.pipeline.policies import BearerTokenCredentialPolicy, RetryPolicy
from azure.core.rest import HttpRequest

from lakeward_adf.auth import get_credential
from lakeward_adf.tools._shared import CONNECT_SECONDS, _client

_ARM = "https://management.azure.com"

# Subscriptions searched at once. A login may have to fetch a token for each (the az CLI starts
# a process every time), so this is kept small.
_WORKERS = 8


@cache
def _arm() -> PipelineClient:
    """For the one call the Data Factory SDK doesn't have. Retries and reuses its connection."""
    login = BearerTokenCredentialPolicy(get_credential(), f"{_ARM}/.default")
    return PipelineClient(_ARM, policies=[RetryPolicy(), login], connection_timeout=CONNECT_SECONDS, read_timeout=30)


def _subscriptions() -> list[str]:
    """Enabled subscriptions the login can see (one ARM call, paged)."""
    url, subs = f"{_ARM}/subscriptions?api-version=2022-12-01", []
    while url:
        response = _arm().send_request(HttpRequest("GET", url))
        response.raise_for_status()
        body = response.json()
        subs += [s["subscriptionId"] for s in body.get("value", []) if s.get("state") == "Enabled"]
        url = body.get("nextLink")
    return subs


def default_subscription() -> str | None:
    """AZURE_SUBSCRIPTION_ID, else the az CLI's default subscription, else None."""
    if sub := os.environ.get("AZURE_SUBSCRIPTION_ID"):
        return sub
    try:  # az writes this file with a UTF-8 BOM
        profile = json.loads((Path.home() / ".azure" / "azureProfile.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return next((s["id"] for s in profile.get("subscriptions", []) if s.get("isDefault")), None)


def _factories_in(subscription_id: str) -> list[dict]:
    client = _client(subscription_id)
    found = [
        {
            "factory_name": f.name,
            "resource_group": f.id.split("/")[4],
            "subscription_id": subscription_id,
            "location": f.location,
            **({"git": git} if (git := _git(f)) else {}),
        }
        for f in client.factories.list()
    ]
    for f in found:  # so the calls that follow don't ask Azure for this again
        _FOUND[f["factory_name"].lower()] = subscription_id, f["resource_group"]
        _remember_git(subscription_id, f["resource_group"], f["factory_name"], f.get("git"))
    return found


def _git(factory) -> str | None:
    """`account/repository (branch main)` of a factory connected to Git, else None."""
    if not (repo := factory.repo_configuration):
        return None
    path = (repo.account_name, getattr(repo, "project_name", None), repo.repository_name)
    return f"{'/'.join(p for p in path if p)} (branch {repo.collaboration_branch})"


_GIT_NOTES: dict[tuple, tuple[float, str | None]] = {}  # target -> (good until, note)
_GIT_NOTE_SECONDS = 600


def git_note(subscription_id: str, resource_group: str, factory_name: str) -> str | None:
    """What to know before changing a definition in a factory connected to Git: this server
    changes the live factory, and ADF Studio's next publish overwrites that from the
    repository. Never raises: the call it is added to may already have changed something."""
    key = (subscription_id, resource_group.lower(), factory_name.lower())
    good_until, note = _GIT_NOTES.get(key, (0.0, None))
    if time.monotonic() < good_until:
        return note
    try:
        git = _git(_client(subscription_id).factories.get(resource_group, factory_name))
    except Exception:
        return (
            f"Could not check whether {factory_name} is connected to Git. If it is, the next publish from ADF "
            "Studio can overwrite changes made here. Ask the human."
        )
    return _remember_git(subscription_id, resource_group, factory_name, git)


def _remember_git(subscription_id: str, resource_group: str, factory_name: str, git: str | None) -> str | None:
    note = git and (
        f"{factory_name} is connected to Git: {git}. This server changes only the live factory, so the next publish "
        "from ADF Studio can overwrite the change. Tell the human this when you propose a change, and that the same "
        "change has to be made in the repository."
    )
    key = (subscription_id, resource_group.lower(), factory_name.lower())
    _GIT_NOTES[key] = (time.monotonic() + _GIT_NOTE_SECONDS, note)
    return note


def list_factories(subscription_id: str | None = None) -> dict:
    """Every factory the login can see, in one subscription or across all of them."""
    factories, skipped = [], []

    def look(sub: str) -> tuple[list[dict], list[dict]]:
        try:
            return _factories_in(sub), []
        except HttpResponseError as exc:  # no access to one subscription must not hide the rest
            return [], [{"subscription_id": sub, "error": exc.message}]

    subscriptions = [subscription_id] if subscription_id else _subscriptions()
    if not subscriptions:
        return {
            "factories": [],
            "note": "This login sees no subscriptions. It probably has no Azure role yet, or only one on a single "
            "factory: then pass factory_name, subscription_id and resource_group.",
        }
    with ThreadPoolExecutor(_WORKERS) as pool:
        for found, failed in pool.map(look, subscriptions):
            factories += found
            skipped += failed
    return {"factories": factories, **({"skipped_subscriptions": skipped} if skipped else {})}


# Factories already found: name -> (subscription, resource group). Names are unique across
# Azure, so it doesn't matter which subscription was searched first. Only hits are kept, so a
# factory created later, or one hidden by a brief ARM error, is found on the next call instead
# of staying "not found" until a restart.
_FOUND: dict[str, tuple[str, str]] = {}


def _locate(
    factory_name: str, subscription_id: str | None, *, only: bool = False, errors: list[str] | None = None
) -> tuple[str, str] | None:
    """(subscription_id, resource_group) of a factory. Looks in `subscription_id` first, then
    in every other subscription the login can see, unless `only` is set. Why a subscription
    could not be searched is added to `errors`."""
    if (known := _FOUND.get(factory_name.lower())) and (not only or known[0] == subscription_id):
        return known

    def look(sub: str) -> tuple[str, str] | None:
        try:
            for f in _factories_in(sub):
                if f["factory_name"].lower() == factory_name.lower():
                    return sub, f["resource_group"]
        except HttpResponseError as exc:
            if errors is not None:
                # The code only: Azure's message names the login's own ids.
                errors.append(getattr(exc.error, "code", None) or type(exc).__name__)
        return None

    found = look(subscription_id) if subscription_id else None
    if not found and not only:
        others = [s for s in _subscriptions() if s != subscription_id]
        pool = ThreadPoolExecutor(_WORKERS)
        try:  # map keeps the order, so the first subscription that has the factory wins
            found = next(filter(None, pool.map(look, others)), None)
        finally:  # a hit doesn't wait for slower subscriptions after it
            pool.shutdown(wait=False, cancel_futures=True)
    return found


class TargetError(ValueError):
    """The call does not say which factory to use, or the factory can't be found."""


# Azure naming rules. Checked before a name reaches the API or the snapshot folder.
_NAME_RULES = {
    "factory_name": re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{1,61}[A-Za-z0-9])"),
    "resource_group": re.compile(r"[-\w.()]{0,89}[-\w()]"),
    "subscription_id": re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}"),
}


def _validated(target: dict) -> dict:
    for key, rule in _NAME_RULES.items():
        if not rule.fullmatch(target[key]):
            raise TargetError(f"Invalid {key}: {target[key]!r}")
    return target


def resolve_target(arguments: dict) -> dict:
    """
    factory: argument, else ADF_FACTORY_NAME.
    subscription: argument, else AZURE_SUBSCRIPTION_ID / az CLI default, else found by search.
    resource group: argument, else ADF_RESOURCE_GROUP when the factory also came from env,
    else looked up from the factory (ADF factory names are globally unique).
    """
    factory = arguments.get("factory_name") or os.environ.get("ADF_FACTORY_NAME")
    if not factory:
        raise TargetError("No factory given. Call list_factories, then pass factory_name.")
    if not _NAME_RULES["factory_name"].fullmatch(factory):
        raise TargetError(f"Invalid factory_name: {factory!r}")
    explicit_sub = arguments.get("subscription_id")
    sub = explicit_sub or default_subscription()
    rg = arguments.get("resource_group")
    if not rg and not arguments.get("factory_name"):
        rg = os.environ.get("ADF_RESOURCE_GROUP")
    if not (explicit_sub and rg):
        # Only a subscription the call names is trusted as is. A default one (env or az CLI)
        # is just where the search starts, even when the call names the resource group: the
        # factory's own subscription wins. An explicit subscription is searched alone. Found
        # factories are remembered, so this costs ARM calls only the first time.
        errors: list[str] = []
        found = _locate(factory, sub, only=bool(explicit_sub), errors=errors)
        if not found:
            where = f"subscription {explicit_sub}" if explicit_sub else "any subscription this login can see"
            if errors:  # "not found" would be wrong: Azure refused to say
                raise TargetError(
                    f"Can't tell whether factory '{factory}' exists: {len(errors)} subscription(s) could not be "
                    "searched. The login probably lacks a role there (Reader to diagnose, Data Factory Contributor "
                    "to change). With a role on the factory only, pass both subscription_id and resource_group. "
                    f"Azure said: {errors[0]}"
                )
            raise TargetError(f"Factory '{factory}' not found in {where}. Call list_factories.")
        sub, rg = explicit_sub or found[0], rg or found[1]
    return _validated({"subscription_id": sub, "resource_group": rg, "factory_name": factory})
