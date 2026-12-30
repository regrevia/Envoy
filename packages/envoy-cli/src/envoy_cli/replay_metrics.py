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
    uncertainty = report.get("clock_error_seconds")
    if uncertainty is not None and (type(uncertainty) not in (int, float) or
                                    not math.isfinite(uncertainty) or uncertainty < 0):
        raise ValueError("Clock uncertainty must be non-negative seconds")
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
                "minute_end_utc": (minute + step).isoformat(),
                "missing_metrics": [name for name, value in counts.items() if value is None],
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
        "clock_error_seconds": uncertainty, "metric": metric, "units": _UNITS, "resolution_seconds": 60,
        "missing_minutes": sum(counts[metric] is None for _, counts, _ in minutes.values()),
        "note": "Full-minute aggregates. Timing within the minute and causality are unknown.",
    }


def review_sessions(path, options):
    """Inspect a scoped, anonymized export without contacting the platform."""
    if (not isinstance(options, dict) or set(options) - {"scope", "session_id"}
            or not isinstance(options.get("scope"), str) or not options["scope"].strip()):
        raise ValueError("Specify the authorized account and date range in scope")
    selected = options.get("session_id")
    if "session_id" in options and (not isinstance(selected, str) or not selected.strip()):
        raise ValueError("Select a session by id")
    status, rows = snapshot(path, review_scope=options["scope"])
    result = {"source": "local_export", "sessions": []}
    if rows is None:
        return {**result, "result": status}
    if selected and selected not in rows:
        return {**result, "result": "not_found"}
    units = {"entries": "visits", "viewers": "people", "new_followers": "people",
             "average_stay_seconds": "seconds"}
    for key, fields in rows.items():
        if selected and key != selected:
            continue
        start = _instant(fields.get("start"))
        duration = fields.get("duration_seconds")
        replay = fields.get("replay", "unknown")
        if (type(duration) is not int or duration <= 0
                or replay not in ("unknown", "available", "unavailable")):
            raise ValueError("Invalid session duration or replay status")
        session = {"id": key, "start_utc": start.isoformat(), "duration_seconds": duration, "replay": replay}
        if selected:
            for name in units:
                value = fields.get(name)
                if value is not None and (type(value) is not int or value < 0):
                    raise ValueError("Expected non-negative whole units or null")
                session[name] = value
            result["units"] = units
        result["sessions"].append(session)
        if len(result["sessions"]) > 100:
            raise ValueError("Narrow the export to at most 100 sessions")
    return {**result, "result": "ready" if rows else "no_data"}
