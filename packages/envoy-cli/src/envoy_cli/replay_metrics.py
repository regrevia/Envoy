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


def _session_table(path, scope, selected):
    """Read an explicitly scoped HTML export as inert data. Never execute page scripts."""
    from .reader import _PageParser, _looks_like_access_challenge, _looks_like_login_wall
    from .local_watch import stamp

    before = stamp(path)
    with path.open("rb") as handle:
        raw = handle.read(8_388_609)
    if len(raw) > 8_388_608 or stamp(path) != before:
        raise ValueError("Session export changed or exceeds 8 MiB")
    parser = _PageParser()
    parser.feed(raw.decode("utf-8-sig"))
    parser.close()
    title, text = " ".join(parser.title_parts), " ".join(parser.text_parts)
    if _looks_like_access_challenge(title, text) or _looks_like_login_wall(title, text):
        return "challenge_required", None
    if any(hint in title + text for hint in ("无权查看", "没有权限", "无访问权限")):
        return "permission_denied", None
    if len(parser.tables) != 1 or parser.tables_truncated or parser._table_stack:
        return "unsupported", None
    table = parser.tables[0]
    if table["caption"] != scope:
        raise ValueError("Verify export scope before selecting a session")
    columns = table["columns"]
    if (len(set(columns)) != len(columns)
            or not {"场次ID", "开播时间", "时长(秒)"}.issubset(columns)):
        return "unsupported", None
    rows = {}
    numeric = {"进房人次": "entries", "观看人数": "viewers", "新增关注人数": "new_followers",
               "平均停留(秒)": "average_stay_seconds", "推荐进房人次": "entries_recommendation",
               "关注进房人次": "entries_following", "搜索进房人次": "entries_search",
               "主页进房人次": "entries_profile", "分享进房人次": "entries_share", "其他进房人次": "entries_other"}
    def number(value):
        if not value.isascii() or not value.isdigit() or len(value) > 18:
            raise ValueError("Invalid session count or duration")
        return int(value)

    for cells in table["rows"]:
        if len(cells) != len(columns):
            return "unsupported", None
        data = dict(zip(columns, cells))
        key = data["场次ID"]
        if not key or len(key) > 160 or key in rows:
            raise ValueError("Missing or duplicate session ID")
        fields = {"start": data["开播时间"], "duration_seconds": number(data["时长(秒)"]),
                  "replay": {"有回放": "available", "无回放": "unavailable"}.get(data.get("回放"), "unknown")}
        for label, name in numeric.items():
            if key == selected and data.get(label) not in (None, "", "-", "--"):
                fields[name] = number(data[label])
        rows[key] = fields
    if not rows and "暂无数据" not in text:
        return "unsupported", None
    return "ok", rows


def review_sessions(path, options):
    """Inspect a scoped, anonymized export without contacting the platform."""
    if (not isinstance(options, dict) or set(options) - {"scope", "session_id", "from", "until", "recording_start"}
            or not isinstance(options.get("scope"), str) or not options["scope"].strip()):
        raise ValueError("Specify the authorized account and date range in scope")
    selected = options.get("session_id")
    if "session_id" in options and (not isinstance(selected, str) or not selected.strip()):
        raise ValueError("Select a session by id")
    begin = _instant(options["from"]) if "from" in options else None
    end = _instant(options["until"]) if "until" in options else None
    if begin and end and begin >= end:
        raise ValueError("Expected from before until")
    recording = _instant(options["recording_start"]) if "recording_start" in options else None
    if recording and not selected:
        raise ValueError("Select a session before aligning a recording")
    html = path.suffix.lower() in {".html", ".htm"}
    if html:
        status, rows = _session_table(path, options["scope"], selected)
    else:
        status, rows = snapshot(path, review_scope=options["scope"])
    result = {"source": "local_table" if html else "local_export", "sessions": []}
    if html:
        result["coverage"] = "exported_rows_only"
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
        if (begin and start < begin) or (end and start >= end):
            continue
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
            channels = {}
            for channel in ("recommendation", "following", "search", "profile", "share", "other"):
                value = fields.get("entries_" + channel)
                if value is not None and (type(value) is not int or value < 0):
                    raise ValueError("Expected non-negative channel visits or null")
                channels[channel] = value
            session["entries_by_channel"] = channels
            result["units"] = {**units, "entries_by_channel": "visits"}
            if recording:
                delta = (start - recording).total_seconds()
                if delta + duration <= 0:
                    raise ValueError("Recording begins after this session")
                session["session_start_in_recording_seconds"] = delta
                session["overlap_start_seconds"] = max(0, delta)
        result["sessions"].append(session)
        if len(result["sessions"]) > 100:
            raise ValueError("Narrow the export to at most 100 sessions")
    result["sessions"].sort(key=lambda row: (row["start_utc"], row["id"]))
    if not result["sessions"]:
        return {**result, "result": "not_found" if selected else "no_data"}
    return {**result, "result": "ready"}
