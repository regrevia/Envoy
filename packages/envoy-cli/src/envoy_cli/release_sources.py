"""Read public publication metadata only. No downloads of assets, packages or code."""

from datetime import datetime
import re


def source_kind(url):
    if isinstance(url, str):
        if re.fullmatch(r"https://api\.github\.com/repos/[\w-]+/[\w-][\w.-]*/events", url, re.ASCII):
            return "github_release_events"
        if re.fullmatch(r"https://registry\.npmjs\.org/[a-z0-9][a-z0-9._-]{0,213}", url):
            return "npm_versions"
    return None


def _published(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z", value):
        raise ValueError("Missing publication time")
    try:
        datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError:
        raise ValueError("Invalid publication time") from None
    return value


def _version(value):
    if (not isinstance(value, str) or not value.strip() or len(value) > 160
            or not value.isprintable()):
        raise ValueError("Invalid release tag")
    return value


def releases(url, data):
    """Return release records and the ordered event window, newest first."""
    records = {}
    window = []
    if source_kind(url) == "npm_versions":
        name = url.rsplit("/", 1)[1]
        if (not isinstance(data, dict) or data.get("name") != name
                or not isinstance(data.get("versions"), dict) or not data["versions"]
                or len(data["versions"]) > 10_000 or not isinstance(data.get("time"), dict)):
            raise ValueError("Expected a complete package version index")
        for key, item in data["versions"].items():
            if not isinstance(item, dict) or item.get("name") != name or item.get("version") != key:
                raise ValueError("Package identity changed")
            records[_version(key)] = {"version": key, "published_at": _published(data["time"].get(key))}
        return records, window

    repo = url.removeprefix("https://api.github.com/repos/").removesuffix("/events")
    if not isinstance(data, list) or not 1 <= len(data) <= 100:
        raise ValueError("No usable GitHub event window")
    for item in data:
        if (not isinstance(item, dict) or not isinstance(item.get("repo"), dict)
                or str(item["repo"].get("name")).lower() != repo.lower() or item.get("public") is not True
                or not isinstance(item.get("type"), str) or not isinstance(item.get("id"), str)
                or not re.fullmatch("[0-9]{1,32}", item["id"]) or item["id"] in window):
            raise ValueError("Invalid public repository event")
        window.append(item["id"])
        if item["type"] != "ReleaseEvent":
            continue
        payload = item.get("payload")
        if not isinstance(payload, dict) or payload.get("action") != "published":
            raise ValueError("Unrecognized release event")
        release = payload.get("release")
        if not isinstance(release, dict) or release.get("draft") is not False or type(release.get("id")) is not int:
            raise ValueError("Invalid published release")
        records[item["id"]] = {"version": _version(release.get("tag_name")),
                               "release_id": release["id"], "published_at": _published(release.get("published_at"))}
    return records, window
