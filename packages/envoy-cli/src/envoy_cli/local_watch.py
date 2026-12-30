"""Bounded snapshot comparison. The caller acknowledges delivery by retaining next_cursor."""

import hashlib
import json
import math
from pathlib import Path
import re
import time

from . import collections, storage
from .release_sources import releases, source_kind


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
    return _decode(raw, str(path), review_scope)


def _decode(raw, identity, review_scope=None):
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
    return digest([identity, data["scope"], data["schema"]]), records


def cache_dir(name):
    directory = storage.resolve_material_root() / name
    if directory.is_symlink():
        raise ValueError("Invalid cache directory")
    directory.mkdir(mode=0o700, exist_ok=True)
    return directory


def _public_snapshot(request, previous, deadline):
    from urllib.parse import urlparse
    import httpx
    from . import http_cache
    from .reader import _is_public_http_url

    url = request["url"]
    label = request.get("scope")
    if not isinstance(url, str) or not isinstance(label, str) or not label.strip():
        raise ValueError("Public snapshots require an HTTPS URL and an explicit scope")
    parsed = urlparse(url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.port not in (None, 443)
            or parsed.username is not None or parsed.query or parsed.fragment or "\\" in url
            or any(ord(c) <= 32 for c in url) or not _is_public_http_url(url, {})):
        raise ValueError("Expected a public HTTPS snapshot URL without credentials, query or fragment")
    scope = digest([url, label, "envoy.snapshot/1"])
    kind = source_kind(url)
    stats = {}
    if kind:
        gate = cache_dir("watch-cursors") / f"poll-{digest(url.lower())}.json"
        from .media import interprocess_file_lock

        with interprocess_file_lock(gate.with_suffix(".lock"), max_wait_seconds=0.5,
                                    busy_message="Another publication check is in progress"):
            after = (collections._read(gate) or {}).get("after", 0)
            if type(after) not in (int, float) or not math.isfinite(after):
                raise ValueError("Invalid publication check time")
            remaining = after - time.time()
            if remaining > 0:
                raise ValueError(f"Publication checks paused. Retry after {math.ceil(remaining)} seconds.")
            collections._write(gate, {"after": time.time() + 60})
    conditional = http_cache.validators(previous)
    headers = {"Accept": "application/json", "Accept-Encoding": "identity", **conditional}
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    try:
        with httpx.Client(timeout=min(10, remaining), trust_env=False, follow_redirects=False) as client:
            with client.stream("GET", url, headers=headers) as response:
                if time.monotonic() >= deadline:
                    raise TimeoutError
                if kind:
                    interval = response.headers.get("x-poll-interval", "60")
                    if not re.fullmatch("[0-9]{1,8}", interval):
                        raise ValueError("Invalid polling interval. Stop polling.")
                    delay = max(60, int(interval))
                    retry = response.headers.get("retry-after", "")
                    if re.fullmatch("[0-9]{1,8}", retry):
                        delay = max(delay, int(retry))
                    collections._write(gate, {"after": time.time() + delay})
                    stats.update(source=kind, min_interval_seconds=delay)
                if response.status_code == 304 and conditional:
                    return None, {}, {"http_status": 304, "bytes": 0, **stats}
                if response.status_code != 200:
                    retry = response.headers.get("retry-after", "")
                    hint = f" Retry after {retry} seconds." if re.fullmatch("[0-9]{1,8}", retry) else ""
                    raise ValueError(f"Snapshot HTTP {response.status_code}. Stop polling and check access." + hint)
                if (response.headers.get("content-encoding", "identity").lower() != "identity"
                        or response.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json"):
                    raise ValueError("Expected an uncompressed JSON export")
                raw = bytearray()
                for chunk in response.iter_bytes():
                    if time.monotonic() >= deadline:
                        raise TimeoutError
                    if len(raw) + len(chunk) > 8_388_608:
                        raise ValueError("Snapshot exceeds 8 MiB")
                    raw.extend(chunk)
                meta = {}
                for key in ("etag", "last-modified"):
                    value = response.headers.get(key, "")
                    if re.fullmatch(r"[ -~]{1,512}", value):
                        meta[key.replace("-", "_")] = value
    except httpx.HTTPError:
        raise ValueError("Public snapshot unavailable. Keep the previous cursor.") from None
    if kind:
        records, window = releases(url, json.loads(raw, object_pairs_hook=_unique))
        if window:
            meta["anchor"] = digest(window[0])
            stats["_window"] = window
        return (scope, records), meta, {"http_status": 200, "bytes": len(raw), **stats}
    identity, records = _decode(raw, url)
    if identity != scope:
        raise ValueError("Unexpected snapshot scope")
    return (scope, records), meta, {"http_status": 200, "bytes": len(raw)}


def stream(request):
    """One bounded polling session. Flush each batch before advancing its cursor."""
    request = dict(request)
    remote = "url" in request
    period = request.pop("interval_seconds", 30 if remote else 2)
    seconds = request.pop("max_work_seconds", 60)
    if (type(period) is not int or not (30 if remote else 1) <= period <= 3600
            or type(seconds) is not int or not 1 <= seconds <= 3600):
        raise ValueError("Invalid polling budget or interval")
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = watch(request, deadline=deadline)
        if result["baseline"]:
            print(json.dumps(result, ensure_ascii=False), flush=True)
        elif result["events"]:
            events = result["events"]
            batch = {k: v for k, v in result.items() if k not in {"events", "next_cursor"}}
            for index, event in enumerate(events, 1):
                line = {**batch, "event": event}
                if index == len(events):
                    line["next_cursor"] = result["next_cursor"]
                print(json.dumps(line, ensure_ascii=False), flush=True)
        request["cursor"] = result["next_cursor"]
        period = max(period, result.get("min_interval_seconds", 0))
        if time.monotonic() + period >= deadline:
            break
        time.sleep(period)


def _changes(records, state, previous, window):
    scope = state["scope"]
    events = []
    if previous is not None:
        if previous.get("scope") != scope:
            raise ValueError("Checkpoint unavailable or source scope changed. Verify the source before restarting.")
        old = previous["rows"]
        if window:
            # A rolling event feed is not a complete inventory. Only consume
            # newer entries when the last acknowledged boundary is still visible.
            ids = [digest(key) for key in window]
            if previous.get("anchor") not in ids:
                raise ValueError("GitHub event gap. Reconcile missed publications before restarting.")
            keys = [key for key in reversed(window[:ids.index(previous["anchor"])]) if key in records]
        elif old.keys() - state["rows"].keys():
            raise ValueError("Missing records. Check completeness before advancing the cursor.")
        else:
            keys = sorted(records)
        for key in keys:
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
                "evidence": {"record_id": key, "revision": digest(current),
                             "previous_revision": digest(prior) if prior else None},
            })
    return events


def watch(request, *, deadline=None):
    remote = "url" in request
    allowed = {"url", "scope"} if remote else {"path"}
    if set(request) - allowed - {"cursor", "cursors"}:
        raise ValueError("Choose one local export or one public HTTPS snapshot")
    kind = source_kind(request.get("url"))
    if kind:
        if request.get("scope", kind) != kind:
            raise ValueError("Unexpected publication scope")
        request = {**request, "scope": kind}
    window = None
    batch = "cursors" in request
    tokens = request.get("cursors", [request["cursor"]] if "cursor" in request else [])
    if batch and (deadline is not None or "cursor" in request or not isinstance(tokens, list)
                  or not 1 <= len(tokens) <= 8):
        raise ValueError("Use 1-8 cursors instead of cursor with watch --once")
    if any(not isinstance(t, str) or not re.fullmatch("[0-9a-f]{64}", t) for t in tokens):
        raise ValueError("Invalid cursor. Omit cursor only to establish a new baseline.")
    root = cache_dir("watch-cursors")

    def checkpoint(token):
        return root / f"watch-{token}.json"

    checkpoints = {}
    total_bytes = 0
    for token in dict.fromkeys(tokens):
        if batch:
            total_bytes += checkpoint(token).stat().st_size
            if total_bytes > 32 * 1024 * 1024:
                raise ValueError("Combined checkpoints exceed 32 MiB. Check separately.")
        prior = collections._read(checkpoint(token))
        if not prior or digest(prior) != token:
            raise ValueError("Checkpoint unavailable. Verify the source before restarting.")
        checkpoints[token] = prior
    if len({prior["scope"] for prior in checkpoints.values()}) > 1:
        raise ValueError("All subscriptions must use the same scope")
    # A 304 can only answer every subscriber if they share one baseline.
    cursor = tokens[0] if len(checkpoints) == 1 else None
    previous = checkpoints.get(cursor)
    validators = {}
    info = {"source": "local_snapshot"}
    if remote:
        expected = digest([request["url"], request.get("scope"), "envoy.snapshot/1"])
        if any(prior["scope"] != expected for prior in checkpoints.values()):
            raise ValueError("Source scope changed. Keep the previous cursor.")
        checked, validators, stats = _public_snapshot(request, previous, deadline or time.monotonic() + 15)
        window = stats.pop("_window", None)
        info = {"source": "public_snapshot", **stats, "checked_at": int(time.time())}
        if not checked:
            output = {"subscriptions": [{"events": []} for _ in tokens]} if batch else {"events": []}
            return {"result": "ready", "baseline": False, "count": len(previous["rows"]),
                    "next_cursor": cursor, **output, **info}
        scope, records = checked
    else:
        scope, records = snapshot(local_file(request.get("path")))

    # Persist hashes and public HTTP validators only, never the export itself.
    state = {**validators, "scope": scope, "rows": {
        digest(key): {digest(name): digest(value) for name, value in fields.items()}
        for key, fields in records.items()
    }}
    next_cursor = digest(state)
    if batch:
        changes = {key: _changes(records, state, prior, window) for key, prior in checkpoints.items()}
        output = {"subscriptions": [{"events": changes[key]} for key in tokens]}
    else:
        output = {"events": _changes(records, state, previous, window)}
    if len(json.dumps(output, ensure_ascii=False)) > 100_000:
        raise ValueError("Too many changes for a single response. Compare smaller scoped exports.")
    if deadline is not None and time.monotonic() >= deadline:
        raise TimeoutError
    if next_cursor not in checkpoints:
        collections._write(checkpoint(next_cursor), state)
    return {"result": "ready", "baseline": not checkpoints, "count": len(records),
            "next_cursor": next_cursor, **output, **info}
