import hashlib
import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from lakeward_adf.audit import STATE_DIR

# Rollback snapshots: content-addressed, like git. Each resource's definition content is
# stored once per unique hash in "_blobs/<hash>.json"; an append-only "_index.jsonl" records
# the ordered timeline of checkpoints (timestamp/reason/state_name/hash), so re-visiting
# identical content (e.g. A -> B -> A) reuses the existing blob instead of duplicating it.
# A per-resource "_cursor.json" tracks which checkpoint the live Azure resource currently
# matches, independent of the index, so back_definition/forward_definition can move through
# history like `git checkout` without ever rewriting the index. Stored under audit.STATE_DIR.
_SNAPSHOT_DIR = STATE_DIR / "_snapshot"


def _snapshot_dir(kind: str, factory_name: str, resource_name: str) -> Path:
    """One directory per resource, grouped by kind first (all pipelines together, etc)."""
    # Names come from tool arguments: never let one escape the snapshot folder
    # ("../x", "a/b", or a Windows drive like "C:x").
    leaf = f"{factory_name}__{resource_name}"
    if any(c in leaf for c in "/\\:") or leaf in (".", ".."):
        raise ValueError(f"Invalid resource name for a snapshot: {leaf!r}")
    d = _SNAPSHOT_DIR / kind / leaf
    if not d.resolve().is_relative_to(_SNAPSHOT_DIR.resolve()):
        raise ValueError(f"Invalid resource name for a snapshot: {leaf!r}")
    d.mkdir(parents=True, exist_ok=True)
    return d


def _blob_dir(kind: str, factory_name: str, resource_name: str) -> Path:
    d = _snapshot_dir(kind, factory_name, resource_name) / "_blobs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _hash_definition(definition: dict | None) -> str | None:
    """
    Short content hash, like a git blob id — identical content always hashes the same, so
    re-visiting an earlier definition (e.g. A -> B -> A) reuses the existing blob instead
    of storing a duplicate copy. None (the action="create" case: resource didn't exist) has
    no content to hash.
    """
    if definition is None:
        return None
    canonical = json.dumps(definition, sort_keys=True).encode()
    return hashlib.sha256(canonical).hexdigest()[:16]


def _write_blob(kind: str, factory_name: str, resource_name: str, definition: dict | None) -> str | None:
    digest = _hash_definition(definition)
    if digest is None:
        return None
    path = _blob_dir(kind, factory_name, resource_name) / f"{digest}.json"
    if not path.exists():
        path.write_text(json.dumps(definition))
    return digest


def _read_blob(kind: str, factory_name: str, resource_name: str, digest: str | None) -> dict | None:
    if digest is None:
        return None
    path = _blob_dir(kind, factory_name, resource_name) / f"{digest}.json"
    definition = json.loads(path.read_text())
    # A blob is named after its content hash: if they no longer match, the file was edited
    # or corrupted on disk, and restoring it would push the wrong definition to Azure.
    if _hash_definition(definition) != digest:
        raise ValueError(
            f"Snapshot file {path} does not match its hash {digest}: it was changed on disk. Nothing was restored."
        )
    return definition


def _index_path(kind: str, factory_name: str, resource_name: str) -> Path:
    return _snapshot_dir(kind, factory_name, resource_name) / "_index.jsonl"


def _cursor_path(kind: str, factory_name: str, resource_name: str) -> Path:
    return _snapshot_dir(kind, factory_name, resource_name) / "_cursor.json"


def _read_cursor(kind: str, factory_name: str, resource_name: str, entries: list[dict]) -> int:
    """
    Sequence number the live Azure resource currently matches. Defaults to the newest
    entry if no cursor has been written yet (resources with history predating this file).
    """
    p = _cursor_path(kind, factory_name, resource_name)
    if p.exists():
        return json.loads(p.read_text())["sequence"]
    return entries[-1]["sequence"]


def _write_cursor(kind: str, factory_name: str, resource_name: str, sequence: int) -> None:
    _cursor_path(kind, factory_name, resource_name).write_text(json.dumps({"sequence": sequence}))


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:40].strip("-") or "state"


def _push_snapshot(
    kind: str,
    factory_name: str,
    resource_name: str,
    *,
    definition: dict | None,
    reason: str,
    change_summary: str | None = None,
    state_name: str | None = None,
    action: str = "exists",
) -> dict:
    """
    Appends one line to this resource's index — a timestamped pointer at the content's
    hash, like a git commit pointing at a tree. Identical content (e.g. re-visiting an
    earlier definition) reuses the existing blob instead of storing it again. Nothing in
    the index is ever rewritten or removed, so every checkpoint stays queryable
    (list_snapshots) and re-visitable (rollback/back/forward) indefinitely.
    `action="create"` is the one special case: it means "the resource did not exist at
    this point" (definition=None, no blob) — moving to it means delete, not restore.
    """
    index_path = _index_path(kind, factory_name, resource_name)
    entries = _list_snapshots(kind, factory_name, resource_name)
    sequence = len(entries) + 1
    digest = _write_blob(kind, factory_name, resource_name, definition)
    entry = {
        "sequence": sequence,
        # The state this one replaced: after a step back, not the line above it in the index.
        "parent": _read_cursor(kind, factory_name, resource_name, entries) if entries else None,
        "state_name": state_name or _slugify(change_summary or reason),
        "action": action,
        "timestamp": datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "reason": reason,
        "change_summary": change_summary,
        "hash": digest,
    }
    with index_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")
    # A genuine create/update always becomes the new "current" state, regardless of
    # where the cursor was left by a previous back_definition/forward_definition call.
    _write_cursor(kind, factory_name, resource_name, sequence)
    return entry


def _ensure_baseline(kind: str, factory_name: str, resource_name: str, current_definition: dict, reason: str) -> None:
    """
    If this resource has no history yet (e.g. it already existed before any create_*/
    update_*_definition call ever touched it), captures its as-found content as the first
    checkpoint ("initial") before any change is applied — otherwise that original state
    would never be nameable or reachable again once the first update overwrites it.
    """
    if not _list_snapshots(kind, factory_name, resource_name):
        _push_snapshot(
            kind,
            factory_name,
            resource_name,
            definition=current_definition,
            reason=reason,
            change_summary="captured as first-seen state",
            state_name="initial",
        )
    else:
        _record_drift(kind, factory_name, resource_name, current_definition)


def _record_drift(kind: str, factory_name: str, resource_name: str, live_definition: dict | None) -> None:
    """
    Called before every write. If the live resource no longer matches the checkpoint the
    cursor points at, someone changed (or deleted) it outside this server, e.g. in ADF
    Studio or CI. That content is snapshotted first ("outside-edit"), so the write that
    follows can never erase it without a way back. No history yet: nothing to compare.
    """
    entries = _list_snapshots(kind, factory_name, resource_name)
    if not entries:
        return
    cursor = _read_cursor(kind, factory_name, resource_name, entries)
    current = next((e for e in entries if e["sequence"] == cursor), entries[-1])
    if _hash_definition(live_definition) == current["hash"]:
        return
    _push_snapshot(
        kind,
        factory_name,
        resource_name,
        definition=live_definition,
        reason="changed outside this server",
        change_summary="found changed outside this server before a write",
        state_name="outside-edit",
        action="exists" if live_definition is not None else "create",
    )


def _list_snapshots(kind: str, factory_name: str, resource_name: str) -> list[dict]:
    """Metadata only (no `definition` blob — that's a separate _read_blob call) for every
    checkpoint, oldest first."""
    index_path = _index_path(kind, factory_name, resource_name)
    if not index_path.exists():
        return []
    with index_path.open("r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _find_snapshot(kind: str, factory_name: str, resource_name: str, state_name: str) -> dict | None:
    """Newest-first search, so a re-used name resolves to its most recent occurrence."""
    for entry in reversed(_list_snapshots(kind, factory_name, resource_name)):
        if entry["state_name"] == state_name:
            return {**entry, "definition": _read_blob(kind, factory_name, resource_name, entry["hash"])}
    return None


def _parent(entry: dict) -> int | None:
    """Sequence of the state this one replaced. History from before parents were recorded
    (v0.1.0) counts as one straight line."""
    return entry.get("parent", entry["sequence"] - 1)


def _step_snapshot(kind: str, factory_name: str, resource_name: str, direction: str) -> dict:
    """
    Finds the state one step through the existing history, without appending anything to the
    index. "back" is the state the current one replaced; "forward" is the newest state that
    replaced the current one. So after A, B, back, C: back goes to A, not to B. Returns either {"error": ...} or the full
    snapshot entry (incl. `definition`) the caller should now apply to the live resource.
    Callers must call _write_cursor(..., entry["sequence"]) themselves once they've
    actually applied the change (so a no-op preview never moves the cursor).
    """
    entries = _list_snapshots(kind, factory_name, resource_name)
    if not entries:
        return {"error": "no_history"}
    cursor = _read_cursor(kind, factory_name, resource_name, entries)
    current = next((e for e in entries if e["sequence"] == cursor), entries[-1])
    if direction == "back":
        found = [e for e in entries if e["sequence"] == _parent(current)]
    else:
        found = [e for e in entries if _parent(e) == current["sequence"]]
    if not found:
        return {"error": f"no_{'earlier' if direction == 'back' else 'later'}_state_available"}
    target = found[-1]
    return {**target, "definition": _read_blob(kind, factory_name, resource_name, target["hash"])}


def _navigate(
    kind: str,
    factory_name: str,
    resource_name: str,
    name_key: str,
    direction: str | None,
    reason: str,
    confirm_delete: bool,
    delete_fn: Callable[[], dict | None],
    apply_fn: Callable[[dict], dict | None],
    live_fn: Callable[[], dict | None],
    state_name: str | None = None,
) -> dict:
    """
    Shared rollback/back/forward engine for every resource kind: moves to the checkpoint
    named `state_name`, or one step in `direction` ("back"/"forward") when it is None.
    `delete_fn` deletes the live resource (used when the target checkpoint predates its
    creation); `apply_fn` pushes the target's stored definition to the live resource and
    returns an error dict on failure, None on success; `live_fn` returns the live definition
    (None if it doesn't exist) so outside edits are snapshotted before the move. Only the
    cursor moves, never the index (see _step_snapshot).
    """
    _record_drift(kind, factory_name, resource_name, live_fn())
    if state_name is None:
        target = _step_snapshot(kind, factory_name, resource_name, direction)
    else:
        target = _find_snapshot(kind, factory_name, resource_name, state_name) or {
            "error": "state_not_found",
            "state_name": state_name,
        }
    if "error" in target:
        return {**target, name_key: resource_name}

    if target["action"] == "create":
        if not confirm_delete:
            return {
                "requires_confirmation": True,
                "would": "delete",
                name_key: resource_name,
                "target_state": target["state_name"],
                "message": (
                    f"Moving to '{target['state_name']}' means this {kind} did not "
                    "exist yet at that point — proceeding will DELETE the live resource in Azure. "
                    "Ask the human before proceeding; call again with confirm_delete=true only "
                    "after they agree."
                ),
            }
        error = delete_fn()  # an error dict means nothing was deleted: history must not move
        if error:
            return error
        _write_cursor(kind, factory_name, resource_name, target["sequence"])
        return {name_key: resource_name, "moved_to": target["state_name"], "deleted": True, "reason": reason}

    error = apply_fn(target["definition"])
    if error:
        return error
    _write_cursor(kind, factory_name, resource_name, target["sequence"])
    return {name_key: resource_name, "moved_to": target["state_name"], "reason": reason}
