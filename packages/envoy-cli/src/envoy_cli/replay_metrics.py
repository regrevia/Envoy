"""Map anonymized minute aggregates onto explicitly calibrated recording segments."""

from datetime import datetime, timedelta, timezone
import math

from .local_watch import digest, local_file, snapshot

_UNITS = {"entries": "visits", "online": "people", "comments": "messages", "gifters": "people"}


def _instant(value):
    if not isinstance(value, str):
        raise ValueError("Provide an ISO timestamp with a UTC offset")
    instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if instant.tzinfo is None:
        raise ValueError("Missing timezone. Calibrate the recording first.")
    return instant.astimezone(timezone.utc)


def _segments(items, duration):
    if not isinstance(items, list) or not 1 <= len(items) <= 100:
        raise ValueError("Calibrate the recording with 1-100 ordered segments")
    segments = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Invalid calibration")
        start, end = _instant(item.get("start")), _instant(item.get("end"))
        offset = item.get("source_seconds")
        if type(offset) not in (int, float) or not 0 <= offset < duration:
            raise ValueError("Specify the original recording offset in seconds")
        stop = offset + (end - start).total_seconds()
        if (end <= start or stop > duration + 0.001
                or segments and (start < segments[-1][1] or offset < segments[-1][3])):
            raise ValueError("Segments overlap or exceed the recording. Check calibration.")
        segments.append((start, end, offset, min(duration, stop)))
    return segments


def minute_cards(report, duration):
    if not isinstance(report, dict) or not isinstance(report.get("metric"), str) or report["metric"] not in _UNITS:
        raise ValueError("Choose entries, online, comments or gifters for the report")
    path = local_file(report.get("path"))
    identity, rows = snapshot(path)
    if identity != digest([str(path), report.get("scope"), "envoy.snapshot/1"]):
        raise ValueError("Verify account, session and report scope")
    segments = _segments(report.get("segments"), duration)
    metric = report["metric"]
    minutes = {}
    for key, fields in rows.items():
        start = _instant(fields.get("minute"))
        if start.second or start.microsecond or start in minutes:
            raise ValueError("Expected unique minute boundaries")
        counts = {name: fields.get(name) for name in _UNITS}
        if any(n is not None and (type(n) is not int or n < 0) for n in counts.values()):
            raise ValueError("Counts must be non-negative integers or null")
        minutes[start] = (key, counts, fields.get("topic"))
    cards = []
    step = timedelta(minutes=1)
    for minute, (key, counts, topic) in minutes.items():
        if not counts[metric]:
            continue
        for start, end, offset, stop in segments:
            left, right = max(start, minute), min(end, minute + step)
            if left >= right:
                continue
            a = offset + (left - start).total_seconds()
            b = min(stop, offset + (right - start).total_seconds())
            if not math.isfinite(b) or b - a < 1:
                continue
            card = {
                "id": key, "minute_utc": minute.isoformat(), "counts": counts,
                "previous": minutes[minute-step][1][metric] if minute-step in minutes else None,
                "next": minutes[minute+step][1][metric] if minute+step in minutes else None,
                "mapped_seconds": [a, b], "partial_minute": b - a < 60,
            }
            if isinstance(topic, str) and topic:
                card["topic"] = topic[:80]
            cards.append(card)
    if not cards and any(counts[metric] for _, counts, _ in minutes.values()):
        raise ValueError("No matching recording interval. Check calibration.")
    return sorted(cards, key=lambda c: (-c["counts"][metric], c["mapped_seconds"][0])), {
        "metric": metric, "units": _UNITS, "resolution_seconds": 60,
        "missing_minutes": sum(counts[metric] is None for _, counts, _ in minutes.values()),
        "note": "Full-minute aggregates. Timing within the minute and causality are unknown.",
    }
