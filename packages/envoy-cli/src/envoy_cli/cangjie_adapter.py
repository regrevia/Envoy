"""Convert an Evidence Pack into another tool's material format.

An adapter is a pure function of a *verified* pack. It never reads the material
record, never fetches, never calls a model and never edits the pack, so a broken
adapter cannot damage evidence or a read. This module holds the interface and one
example (Cangjie); other integrations follow the same two functions and stay out
of the core read path.

The corpus adapter contract:

- ``convert(pack_dir)`` returns a JSON-serialisable dict, or raises ``AdapterError``.
- ``write(result, out_path)`` writes that dict atomically and returns the path.
- A conversion carries ``pack_id``, every locator unchanged, and labels text a
  model produced (ASR transcript, OCR) as inferred rather than original.
- Nothing is distilled here. Selecting the claims worth keeping is the caller's
  job, and it is the one step that costs model calls.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections import defaultdict, deque
from pathlib import Path
from urllib.parse import urlsplit

from . import evidence_pack

SCHEMA = "envoy.cangjie-material/1"
ADAPTER_NAME = "cangjie"

# Locator kinds whose text a model produced. Original captions and page text keep
# ``source``; this set only decides what may be claimed as verbatim source text.
_INFERRED_KINDS = {"image_region"}
_TIMED_KINDS = {"video_time", "audio_time"}


class AdapterError(RuntimeError):
    """A pack cannot be converted; nothing was written."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _canonical(payload) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n"


def _read_json(path: Path) -> dict:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise AdapterError("pack_unreadable", f"{path} cannot be read: {exc}") from exc
    if not isinstance(payload, dict):
        raise AdapterError("pack_unreadable", f"{path} does not hold a JSON object")
    return payload


def _read_index(pack_dir: Path) -> list[dict]:
    payload = json.loads((pack_dir / "references" / "evidence-index.json").read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise AdapterError("pack_unreadable", "evidence-index.json must be a list")
    return [entry for entry in payload if isinstance(entry, dict)]


def _locator_kind(entry: dict) -> str:
    locator = entry.get("locator")
    return str(locator.get("type") or "") if isinstance(locator, dict) else ""


def _origin(entry: dict, metadata: dict) -> str:
    if entry.get("origin") in {"asr", "ocr"}:
        return "inferred"
    kind = _locator_kind(entry)
    if kind in _TIMED_KINDS and str(metadata.get("transcript_source") or "") == "asr":
        return "inferred"
    if kind in _INFERRED_KINDS and metadata.get("ocr_applied"):
        return "inferred"
    return "source"


def _coverage(pack: dict) -> dict:
    return {
        "unresolved": list(pack.get("unresolved") or []),
        "truncated_evidence_ids": list(pack.get("truncated_evidence_ids") or []),
    }


def to_cangjie_material(pack_dir: str | Path, *, previous_pack: str | Path | None = None) -> dict:
    """Turn one verified pack into a Cangjie-shaped material document.

    Deliberately flat: segments in reading order, each with its original locator
    and origin, plus the coverage gap. Cangjie may slice this differently; the
    text and the places are what must survive.
    """

    root = Path(pack_dir).expanduser()
    report = evidence_pack.verify_pack(root)
    if not report["valid"]:
        raise AdapterError(
            "pack_invalid",
            "the pack does not match its own manifest; convert a fresh export instead",
        )
    manifest = _read_json(root / "manifest.json")
    document = _read_json(root / "source" / "document.json")
    metadata = _read_json(root / "source" / "metadata.json")
    coverage = _read_json(root / "coverage.json")

    owners = {}
    for section in document.get("sections") or []:
        for evidence_id in section.get("evidence_ids") or []:
            owners.setdefault(evidence_id, section.get("section_id"))
    section_ids = [section.get("section_id") for section in document.get("sections") or []]
    rank = {section_id: index for index, section_id in enumerate(section_ids)}

    segments: list[dict] = []
    for position, entry in enumerate(_read_index(root)):
        evidence_id = str(entry.get("evidence_id") or "")
        relative = str(entry.get("file") or "")
        if not evidence_id or not relative:
            raise AdapterError("pack_unreadable", "an evidence entry is missing its id or file")
        try:
            raw = (root / relative).read_text(encoding="utf-8")
        except OSError as exc:
            raise AdapterError("pack_unreadable", f"{relative} cannot be read: {exc}") from exc
        # Evidence files end with one newline for readable diffs; ``chars`` is the
        # length of the quote itself, so the segment carries the quote, not the file
        # formatting. The digest still covers the file as written.
        text = raw[: int(entry.get("chars") or len(raw))] if entry.get("chars") else raw.rstrip("\n")
        section_id = owners.get(evidence_id)
        segments.append(
            {
                "segment_id": evidence_id,
                "section_id": section_id,
                "order": (rank.get(section_id, len(rank)), int(entry.get("order", position))),
                "text": text,
                "locator": entry.get("locator"),
                "locator_kind": _locator_kind(entry) or None,
                "origin": _origin(entry, metadata),
                "evidence_id": evidence_id,
                "sha256": entry.get("sha256"),
            }
        )
    segments.sort(key=lambda segment: (segment["order"][0], segment["order"][1], segment["segment_id"]))
    for segment in segments:
        del segment["order"]

    result = {
        "schema_version": SCHEMA,
        "pack_id": manifest.get("pack_id"),
        "source": {
            **{key: document.get("source", {}).get(key) for key in ("source_id", "type", "title", "url", "revision")},
            "material_id": document.get("source", {}).get("material_id"),
        },
        "segments": segments,
        "coverage": _coverage(coverage),
        "adapter": {
            "name": ADAPTER_NAME,
            "distilled": False,
            "note": "Verbatim segments only; no claims were extracted and no model was called.",
        },
    }

    if previous_pack is not None:
        previous = to_cangjie_material(previous_pack)
        result["changes"] = _changes(previous, result)
    return result


def _changes(previous: dict, current: dict) -> dict:
    """Match content before positions so inserting a page does not invalidate the rest."""
    old, new = previous["source"], current["source"]
    url = old["url"] or ""
    left, right = urlsplit(url), urlsplit(new["url"] or "")
    same_local = (
        left.scheme in {"envoy-local-pdf", "envoy-local-document", "envoy-local-video"}
        and left.scheme == right.scheme
        and left.netloc == right.netloc == "sha256"
        and Path(left.path).name == Path(right.path).name
    )
    if old["type"] != new["type"] or not url or (url != new["url"] and not same_local):
        raise AdapterError("source_mismatch", "choose two exports of the same source")

    def location(segment):
        locator = dict(segment["locator"] or {})
        for key in ("source_url", "quote"):
            locator.pop(key, None)
        return _canonical(locator)

    def content(segment):
        return segment["sha256"], segment["origin"]

    # Equal prefixes do not establish equality of the unexported tails.
    old_truncated = set(previous["coverage"]["truncated_evidence_ids"])
    new_truncated = set(current["coverage"]["truncated_evidence_ids"])

    before = {s["evidence_id"]: s for s in previous["segments"]}
    after = {s["evidence_id"]: s for s in current["segments"]}
    pairs = {"unchanged": {}, "moved": {}, "modified": {}}
    for kind, key in (
        ("unchanged", lambda s: (content(s), location(s))),
        ("moved", content),
        ("modified", location),
    ):
        candidates = defaultdict(deque)
        for prior_id, segment in before.items():
            if kind == "modified" or prior_id not in old_truncated:
                candidates[key(segment)].append(prior_id)
        for new_id, segment in list(after.items()):
            if kind != "modified" and new_id in new_truncated:
                continue
            matches = candidates.get(key(segment))
            if matches:
                prior_id = matches.popleft()
                pairs[kind][prior_id] = new_id
                del before[prior_id]
                del after[new_id]

    return {
        "previous_pack_id": previous["pack_id"],
        "previous_revision": old["revision"],
        "previous_material_id": old["material_id"],
        "added": list(after),
        "missing": list(before),
        **pairs,
        "coverage_changed": previous["coverage"] != current["coverage"],
    }


def impacted_units(changes: dict) -> list[str]:
    """Only report direct evidence references. Never edit the unit store."""
    from . import knowledge_units

    affected = set(changes["modified"]) | set(changes["missing"]) | set(changes["moved"])
    if not affected:
        return []
    result = []
    for path in sorted(knowledge_units.units_dir().glob("ku-*.json")):
        try:
            unit = knowledge_units.load_unit(path.stem)
        except knowledge_units.UnitError as exc:
            raise AdapterError("unit_unreadable", str(exc)) from exc
        if any(
            ref.get("material_id") == changes["previous_material_id"]
            and ref.get("evidence_id") in affected
            and ref.get("source_revision", changes["previous_revision"]) == changes["previous_revision"]
            for ref in unit.get("source_refs") or []
        ):
            result.append(path.stem)
    return result


def _markdown(result: dict) -> str:
    """Cangjie reads Markdown directly. Send only new evidence for an update."""
    changes = result.get("changes")
    selected = None
    lines = [f"# {result['source']['title']}", "", f"Evidence pack: {result['pack_id']}"]
    if changes:
        selected = set(changes["added"]) | set(changes["modified"].values())
        lines.append(f"Update from {changes['previous_pack_id']}. Only new or modified passages follow.")
        if changes["missing"]:
            lines.append("Absent from this export, not confirmed deleted: " + ", ".join(changes["missing"]))
        for old, new in changes["moved"].items():
            lines.append(f"Moved evidence: {old} → {new}")
        if changes.get("affected_unit_ids"):
            lines.append("Review knowledge units: " + ", ".join(changes["affected_unit_ids"]))
    for gap in result["coverage"]["unresolved"]:
        lines.append(f"Coverage gap: {gap}")
    for segment in result["segments"]:
        key = segment["evidence_id"]
        if selected is not None and key not in selected:
            continue
        locator = json.dumps(segment["locator"], ensure_ascii=False, sort_keys=True)
        lines.extend(["", f"## {key} ({segment['origin']})", "", locator, "", segment["text"]])
    return "\n".join(lines) + "\n"


def write(result: dict, out_path: str | Path) -> Path:
    """Write the conversion atomically; an existing file is replaced, not merged."""

    target = Path(out_path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=f".{target.name}.tmp-", dir=str(target.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
            stream.write(_markdown(result) if target.suffix.lower() == ".md" else _canonical(result))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return target


def render_summary(result: dict, path: str | Path) -> str:
    segments = result.get("segments") or []
    inferred = sum(1 for segment in segments if segment.get("origin") == "inferred")
    gaps = len(result.get("coverage", {}).get("unresolved") or [])
    changes = result.get("changes")
    summary = []
    if changes:
        summary.append("  " + ", ".join(
            f"{len(changes[key])} {key}" for key in ("added", "modified", "moved", "missing", "unchanged")
        ))
        if "affected_unit_ids" in changes:
            summary.append(f"  units to review: {len(changes['affected_unit_ids'])}")
    return "\n".join(
        [
            f"Wrote {path}",
            f"  source: {result['source'].get('title')} ({result['source'].get('type')})",
            f"  source segments: {len(segments)} ({inferred} inferred)",
            f"  coverage gaps: {gaps}",
            *summary,
            "  distilled: no (no model was called)",
        ]
    )
