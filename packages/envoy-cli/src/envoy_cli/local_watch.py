"""One offline comparison. The caller acknowledges delivery by retaining next_cursor."""

import hashlib
import json
import math
from pathlib import Path
import re

from . import collections, storage


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def local_file(value):
    if not isinstance(value, str) or not value:
        raise ValueError("A local path is required")
    path = Path(value).expanduser()
    if path.is_symlink() or not path.is_file():
        raise ValueError("Choose a regular local file")
    return path.resolve()


def stamp(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Repeated JSON key in snapshot")
    return result


def snapshot(path, *, review_scope=None):
    before = stamp(path)
    with path.open("rb") as handle:
        raw = handle.read(8_388_609)
    if len(raw) > 8_388_608 or stamp(path) != before:
        raise ValueError("Snapshot is changing or exceeds 8 MiB")
    data = json.loads(raw, object_pairs_hook=_unique)
    if review_scope is not None:
        if (not isinstance(data, dict) or data.get("schema") != "envoy.snapshot/1"
                or data.get("scope") != review_scope):
            raise ValueError("Verify report scope and schema")
        if data.get("status") in ("challenge_required", "permission_denied", "unsupported"):
            return data["status"], None
    if (not isinstance(data, dict) or data.get("schema") != "envoy.snapshot/1"
            or data.get("complete") is not True or data.get("status") != "ok"
            or not isinstance(data.get("scope"), str) or not data["scope"].strip()):
        raise ValueError("A complete successful snapshot with an account and query scope is required")
    rows = data.get("records")
    if (not isinstance(rows, list) or type(data.get("count")) is not int
            or len(rows) != data["count"] or len(rows) > 10_000):
        raise ValueError("Check snapshot record count and pagination")
    records = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid row")
        key, fields = row.get("id"), row.get("fields")
        if (not isinstance(key, str) or not key.strip() or len(key) > 160 or key in records
                or not isinstance(fields, dict) or not fields or len(fields) > 64):
            raise ValueError("Each row needs a unique stable id and 1-64 fields")
        for value in fields.values():
            if isinstance(value, (dict, list)) or isinstance(value, float) and not math.isfinite(value):
                raise ValueError("Snapshot fields must be scalar values")
        records[key] = fields
    return digest([str(path), data["scope"], data["schema"]]), records


def cache_dir(name):
    directory = storage.resolve_material_root() / name
    if directory.is_symlink():
        raise ValueError("Invalid cache directory")
    directory.mkdir(mode=0o700, exist_ok=True)
    return directory


def watch(request):
    if set(request) - {"path", "cursor"}:
        raise ValueError("watch accepts path and optional cursor")
    path = local_file(request.get("path"))
    cursor = request.get("cursor")
    if "cursor" in request and (not isinstance(cursor, str) or not re.fullmatch("[0-9a-f]{64}", cursor)):
        raise ValueError("Invalid cursor. Omit cursor only to establish a new baseline.")
    scope, records = snapshot(path)
    root = cache_dir("watch-cursors")

    def checkpoint(token):
        return root / f"watch-{token}.json"

    # Only opaque identities and field hashes persist, never the export itself.
    state = {"scope": scope, "rows": {
        digest(key): {digest(name): digest(value) for name, value in fields.items()}
        for key, fields in records.items()
    }}
    next_cursor = digest(state)
    events = []
    if cursor is not None:
        previous = collections._read(checkpoint(cursor))
        if not previous or digest(previous) != cursor or previous.get("scope") != scope:
            raise ValueError("Checkpoint unavailable or source scope changed. Verify the source before restarting.")
        old = previous["rows"]
        if old.keys() - state["rows"].keys():
            raise ValueError("Missing records. Check completeness before advancing the cursor.")
        for key in sorted(records):
            prior = old.get(digest(key))
            current = state["rows"][digest(key)]
            if current == prior:
                continue
            fields = records[key]
            if prior and prior.keys() - current.keys():
                raise ValueError("Missing fields. Use explicit null for unknown values.")
            events.append({
                "event_id": digest([scope, key, prior, current]),
                "kind": "updated" if prior else "added", "id": key,
                "changes": {name: value for name, value in fields.items()
                            if (prior or {}).get(digest(name)) != current[digest(name)]},
                "evidence": {"record_id": key, "revision": digest(current)},
            })
    if len(json.dumps(events, ensure_ascii=False)) > 100_000:
        raise ValueError("Too many changes for a single response. Compare smaller scoped exports.")
    if cursor != next_cursor:
        collections._write(checkpoint(next_cursor), state)
    return {"result": "ready", "baseline": cursor is None, "count": len(records),
            "next_cursor": next_cursor, "events": events, "source": "local_snapshot"}
