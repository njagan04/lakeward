import hashlib
import json
import re
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from lakeward_core import state

# Rollback snapshots: content-addressed, like git. Each resource's definition content is
# stored once per unique hash in "_blobs/<hash>.json"; an append-only "_index.jsonl" records
# the ordered timeline of checkpoints (timestamp/reason/state_name/hash), so re-visiting
# identical content (e.g. A -> B -> A) reuses the existing blob instead of duplicating it.
# A per-resource "_cursor.json" tracks which checkpoint the live resource currently
# matches, independent of the index, so back_definition/forward_definition can move through
# history like `git checkout` without ever rewriting the index. Stored in state.snapshots().


def snapshot_dir(kind: str, target_name: str, resource_name: str) -> Path:
    """One directory per resource, grouped by kind first (all pipelines together, etc)."""
    # Names come from tool arguments: never let one escape the snapshot folder
    # ("../x", "a/b", or a Windows drive like "C:x").
    leaf = f"{target_name}__{resource_name}"
    if any(c in leaf for c in "/\\:") or leaf in (".", ".."):
        raise ValueError(f"Invalid resource name for a snapshot: {leaf!r}")
    d = state.snapshots() / kind / leaf
    if not d.resolve().is_relative_to(state.snapshots().resolve()):
        raise ValueError(f"Invalid resource name for a snapshot: {leaf!r}")
    d.mkdir(parents=True, exist_ok=True)
    return d


# ponytail: one lock per resource, inside this process. Two servers sharing a state folder can
# still interleave; that needs a lock file.
_LOCKS: dict[tuple[str, str, str], threading.Lock] = {}


def lock(kind: str, target_name: str, resource_name: str) -> threading.Lock:
    """Held around a change, so that changes to the same resource wait for each other. Each one
    reads the platform, writes it and then records history: interleaved, history would name the
    wrong version as the live one. Names that differ only in case share a lock."""
    return _LOCKS.setdefault((kind, target_name.lower(), resource_name.lower()), threading.Lock())


def move_history(kind: str, target_name: str, resource_name: str, new_name: str) -> None:
    """For a resource that was created again and got another name (or id) from the platform."""
    old = snapshot_dir(kind, target_name, resource_name)
    new = snapshot_dir(kind, target_name, new_name)
    new.rmdir()  # just made, and empty: a platform never gives out an id that has history
    old.rename(new)


def _blob_dir(kind: str, target_name: str, resource_name: str) -> Path:
    d = snapshot_dir(kind, target_name, resource_name) / "_blobs"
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


def _write_blob(kind: str, target_name: str, resource_name: str, definition: dict | None) -> str | None:
    digest = _hash_definition(definition)
    if digest is None:
        return None
    path = _blob_dir(kind, target_name, resource_name) / f"{digest}.json"
    if not path.exists():
        path.write_text(json.dumps(definition))
    return digest


def _read_blob(kind: str, target_name: str, resource_name: str, digest: str | None) -> dict | None:
    if digest is None:
        return None
    path = _blob_dir(kind, target_name, resource_name) / f"{digest}.json"
    definition = json.loads(path.read_text())
    # A blob is named after its content hash: if they no longer match, the file was edited
    # or corrupted on disk, and restoring it would push the wrong definition to the platform.
    if _hash_definition(definition) != digest:
        raise ValueError(
            f"Snapshot file {path} does not match its hash {digest}: it was changed on disk. Nothing was restored."
        )
    return definition


def _index_path(kind: str, target_name: str, resource_name: str) -> Path:
    return snapshot_dir(kind, target_name, resource_name) / "_index.jsonl"


def _cursor_path(kind: str, target_name: str, resource_name: str) -> Path:
    return snapshot_dir(kind, target_name, resource_name) / "_cursor.json"


def _read_cursor(kind: str, target_name: str, resource_name: str, entries: list[dict]) -> int:
    """
    Sequence number the live resource currently matches. Defaults to the newest
    entry if no cursor has been written yet (resources with history predating this file).
    """
    p = _cursor_path(kind, target_name, resource_name)
    if p.exists():
        return json.loads(p.read_text())["sequence"]
    return entries[-1]["sequence"]


def _write_cursor(kind: str, target_name: str, resource_name: str, sequence: int, live: str | None = None) -> None:
    """`live`: the hash of what the platform made of that state, if it was read back (see navigate)."""
    cursor = {"sequence": sequence, **({"live": live} if live else {})}
    _cursor_path(kind, target_name, resource_name).write_text(json.dumps(cursor))


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:40].strip("-") or "state"


def push_snapshot(
    kind: str,
    target_name: str,
    resource_name: str,
    *,
    definition: dict | None,
    reason: str,
    change_summary: str | None = None,
    state_name: str | None = None,
    action: str = "exists",
    details: dict | None = None,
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
    index_path = _index_path(kind, target_name, resource_name)
    entries = list_snapshots(kind, target_name, resource_name)
    sequence = len(entries) + 1
    digest = _write_blob(kind, target_name, resource_name, definition)
    entry = {
        "sequence": sequence,
        # The state this one replaced: after a step back, not the line above it in the index.
        "parent": _read_cursor(kind, target_name, resource_name, entries) if entries else None,
        "state_name": state_name or _slugify(change_summary or reason),
        "action": action,
        "timestamp": datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "reason": reason,
        "change_summary": change_summary,
        "hash": digest,
        **(details or {}),
    }
    with index_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")
    # A genuine create/update always becomes the new "current" state, regardless of
    # where the cursor was left by a previous back_definition/forward_definition call.
    _write_cursor(kind, target_name, resource_name, sequence)
    return entry


def ensure_baseline(kind: str, target_name: str, resource_name: str, current_definition: dict, reason: str) -> bool:
    """
    If this resource has no history yet (e.g. it already existed before any create_*/
    update_*_definition call ever touched it), captures its as-found content as the first
    checkpoint ("initial") before any change is applied — otherwise that original state
    would never be nameable or reachable again once the first update overwrites it.
    True if the resource was changed outside this server since the last saved state.
    """
    if not list_snapshots(kind, target_name, resource_name):
        push_snapshot(
            kind,
            target_name,
            resource_name,
            definition=current_definition,
            reason=reason,
            change_summary="captured as first-seen state",
            state_name="initial",
        )
        return False
    return _record_drift(kind, target_name, resource_name, current_definition)


def _record_drift(kind: str, target_name: str, resource_name: str, live_definition: dict | None) -> bool:
    """
    Called before every write. If the live resource no longer matches the checkpoint the
    cursor points at, someone changed (or deleted) it outside this server, e.g. in the
    platform's own editor or CI. That content is snapshotted first ("outside-edit"), so the write that
    follows can never erase it without a way back. No history yet: nothing to compare.
    """
    entries = list_snapshots(kind, target_name, resource_name)
    if not entries:
        return False
    cursor = _read_cursor(kind, target_name, resource_name, entries)
    current = next((e for e in entries if e["sequence"] == cursor), entries[-1])
    path = _cursor_path(kind, target_name, resource_name)
    ours = {
        current["hash"],
        json.loads(path.read_text()).get("live", current["hash"]) if path.exists() else current["hash"],
    }
    if _hash_definition(live_definition) in ours:
        return False
    # Each gets its own name: a rollback to one, asked about first and then confirmed, must not
    # find a newer one of the same name the second time.
    before = sum(e["state_name"].startswith("outside-edit") for e in entries)
    push_snapshot(
        kind,
        target_name,
        resource_name,
        definition=live_definition,
        reason="changed outside this server",
        change_summary="found changed outside this server before a write",
        state_name=f"outside-edit-{before + 1}" if before else "outside-edit",
        action="exists" if live_definition is not None else "create",
    )
    return True


def list_snapshots(kind: str, target_name: str, resource_name: str) -> list[dict]:
    """Metadata only (no `definition` blob — that's a separate _read_blob call) for every
    checkpoint, oldest first."""
    index_path = _index_path(kind, target_name, resource_name)
    if not index_path.exists():
        return []
    with index_path.open("r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _find_snapshot(kind: str, target_name: str, resource_name: str, state_name: str) -> dict | None:
    """Newest-first search, so a re-used name resolves to its most recent occurrence."""
    for entry in reversed(list_snapshots(kind, target_name, resource_name)):
        if entry["state_name"] == state_name:
            return {**entry, "definition": _read_blob(kind, target_name, resource_name, entry["hash"])}
    return None


def _parent(entry: dict) -> int | None:
    """Sequence of the state this one replaced. History from before parents were recorded
    (v0.1.0) counts as one straight line."""
    return entry.get("parent", entry["sequence"] - 1)


def _step_snapshot(kind: str, target_name: str, resource_name: str, direction: str) -> dict:
    """
    Finds the state one step through the existing history, without appending anything to the
    index. "back" is the state the current one replaced; "forward" is the newest state that
    replaced the current one. So after A, B, back, C: back goes to A, not to B. Returns either {"error": ...} or the full
    snapshot entry (incl. `definition`) the caller should now apply to the live resource.
    Callers must call _write_cursor(..., entry["sequence"]) themselves once they've
    actually applied the change (so a no-op preview never moves the cursor).
    """
    entries = list_snapshots(kind, target_name, resource_name)
    if not entries:
        return {"error": "no_history"}
    cursor = _read_cursor(kind, target_name, resource_name, entries)
    current = next((e for e in entries if e["sequence"] == cursor), entries[-1])
    if direction == "back":
        found = [e for e in entries if e["sequence"] == _parent(current)]
    else:
        found = [e for e in entries if _parent(e) == current["sequence"]]
    if not found:
        return {"error": f"no_{'earlier' if direction == 'back' else 'later'}_state_available"}
    target = found[-1]
    return {**target, "definition": _read_blob(kind, target_name, resource_name, target["hash"])}


def navigate(
    kind: str,
    target_name: str,
    resource_name: str,
    name_key: str,
    direction: str | None,
    reason: str,
    confirm_delete: bool,
    delete_fn: Callable[[], dict | None],
    apply_fn: Callable[[dict], dict | None],
    live_fn: Callable[[], dict | None],
    state_name: str | None = None,
    read_back_fn: Callable[[], dict | None] | None = None,
) -> dict:
    """
    Shared rollback/back/forward engine for every resource kind: moves to the checkpoint
    named `state_name`, or one step in `direction` ("back"/"forward") when it is None.
    `delete_fn` deletes the live resource (used when the target checkpoint predates its
    creation); `apply_fn` pushes the target's stored definition to the live resource and
    returns an error dict on failure, None on success; `live_fn` returns the live definition
    (None if it doesn't exist) so outside edits are snapshotted before the move. Only the
    cursor moves, never the index (see _step_snapshot).
    `read_back_fn` returns the live definition after the move, for a platform that fills in defaults:
    without it, the next move would take those for an edit made outside, and lose the way forward.
    """
    _record_drift(kind, target_name, resource_name, live_fn())
    if state_name is None:
        target = _step_snapshot(kind, target_name, resource_name, direction)
    else:
        target = _find_snapshot(kind, target_name, resource_name, state_name) or {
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
                    "exist yet at that point — proceeding will DELETE the live resource. "
                    "Ask the human before proceeding; call again with confirm_delete=true only "
                    "after they agree."
                ),
            }
        error = delete_fn()  # an error dict means nothing was deleted: history must not move
        if error:
            return error
        _write_cursor(kind, target_name, resource_name, target["sequence"])
        return {name_key: resource_name, "moved_to": target["state_name"], "deleted": True, "reason": reason}

    error = apply_fn(target["definition"])
    if error:
        # A question for the human has to say what they agree to.
        return {**error, "target_state": target["state_name"]} if error.get("requires_confirmation") else error
    # Written before the read back too: if that fails, the move was still made.
    _write_cursor(kind, target_name, resource_name, target["sequence"])
    if read_back_fn:
        live = _hash_definition(read_back_fn())
        _write_cursor(kind, target_name, resource_name, target["sequence"], live)
    return {name_key: resource_name, "moved_to": target["state_name"], "reason": reason}
