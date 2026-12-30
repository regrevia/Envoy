"""Persisted authentication requests.

A site that wants a signed-in session stops a read with ``auth_required``.
That stop has to be a step a human can act on and a later run can find
again, so the request is written to disk with a stable id, the link that
triggered it, and the reason. Nothing here stores credentials: the record
holds a site, a URL, a status and the verification outcome.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlparse, urlunsplit

from .permissions import restrict_to_owner

ACTION_TTL_SECONDS = 24 * 3600
STATUSES = (
    "pending",
    "verifying",
    "ok",
    "failed",
    "expired",
    "canceled",
)


def auth_root() -> Path:
    override = os.environ.get("ENVOY_AUTH_DIR")
    if override:
        return Path(override).expanduser()
    local = os.environ.get("ENVOY_LOCAL_DATA_DIR")
    if local:
        return Path(local).expanduser() / "auth"
    return Path.home() / ".envoy" / "auth"


def actions_dir() -> Path:
    path = auth_root() / "actions"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    restrict_to_owner(path, directory=True)
    return path


def profile_session_path() -> Path:
    """Where the hosts the profile is known to be signed in for are listed.

    Reading that profile costs a browser launch, so every non-browser leg (the
    page fetch, the yt-dlp cookie jar) checks this cheap marker first: only a
    host that a real interactive sign-in actually completed is worth the cost.
    """

    path = auth_root() / "profile-sessions.json"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def _profile_session_hosts() -> dict[str, float]:
    try:
        payload = json.loads(profile_session_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    hosts = payload.get("hosts") if isinstance(payload, dict) else None
    if not isinstance(hosts, dict):
        return {}
    return {str(key).lower(): float(value or 0) for key, value in hosts.items()}


def session_cookie_host(host: str) -> str:
    name = (host or "").strip().lower()
    return "www.youtube.com" if name == "youtu.be" else name


def mark_profile_session(host: str) -> None:
    """Record that ``host`` now answers a signed-in session in the profile."""

    name = session_cookie_host(host)
    if not name:
        return
    stored = _profile_session_hosts()
    stored[name] = _now()
    try:
        _write(profile_session_path(), {"hosts": stored})
    except OSError:
        pass


def clear_profile_sessions(host: str | None = None) -> int:
    """Invalidate profile-cookie reuse immediately, including in other processes."""

    stored = _profile_session_hosts()
    target = session_cookie_host(host or "")
    kept = stored
    if target:
        kept = {
            name: stamp for name, stamp in stored.items()
            if not (
                name == target
                or name.endswith("." + target)
                or target.endswith("." + name)
            )
        }
    removed = len(stored) - len(kept)
    path = profile_session_path()
    try:
        if not target or not kept:
            path.unlink(missing_ok=True)
            if not target:
                removed = len(stored)
        elif removed:
            _write(path, {"hosts": kept})
    except OSError:
        return 0
    return removed


def profile_session_known(host: str) -> bool:
    """True when a sign-in was completed in this profile for ``host`` or its parent."""

    name = session_cookie_host(host)
    if not name:
        return False
    for stored in _profile_session_hosts():
        known = session_cookie_host(stored)
        if name == known or name.endswith("." + known) or known.endswith("." + name):
            return True
    return False


def valid_action_id(action_id: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", action_id))


def _action_path(action_id: str) -> Path:
    return actions_dir() / f"{action_id}.json"


def _now() -> float:
    return time.time()


def _iso(value: float | None = None) -> str:
    return datetime.fromtimestamp(value or _now(), timezone.utc).isoformat()


def _write(path: Path, payload: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8", newline="")
    restrict_to_owner(tmp)
    os.replace(tmp, path)
    restrict_to_owner(path)


def _host_of(url: str) -> str:
    return (urlparse(str(url or "")).hostname or "").lower()


def redact_auth_url(value: str) -> str:
    """Remove URL userinfo before an auth URL is persisted or returned."""

    text = str(value or "")
    parts = urlparse(text)
    if not parts.username and not parts.password:
        return text
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    if parts.port:
        host = f"{host}:{parts.port}"
    return urlunsplit((parts.scheme, host, parts.path, parts.query, parts.fragment))


def redact_auth_result_url(value: str) -> str:
    """Redact OAuth codes, tokens and fragments from a display-only auth URL."""

    from .reader import _redact_url

    return _redact_url(redact_auth_url(value))


def validate_auth_url(value: str) -> str:
    """Require a credential-free URL and upgrade remote HTTP to HTTPS."""

    text = str(value or "").strip()
    parts = urlparse(text)
    if parts.username or parts.password:
        raise ValueError("A sign-in URL must not contain a username or password")
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError("A sign-in action needs an HTTP or HTTPS source URL")
    from .reader import _is_sensitive_query_key

    for key, _value in parse_qsl(parts.query, keep_blank_values=True):
        if _is_sensitive_query_key(key):
            raise ValueError("A sign-in URL must not contain credentials or OAuth codes in its query")
    host = (parts.hostname or "").lower()
    try:
        loopback = (
            host == "localhost"
            or host.endswith(".localhost")
            or ipaddress.ip_address(host).is_loopback
        )
    except ValueError:
        loopback = False
    if parts.scheme == "http" and not loopback:
        return urlunsplit(("https", parts.netloc, parts.path, parts.query, parts.fragment))
    return text


def create_auth_action(
    source_url: str,
    *,
    purpose: str = "read",
    reason: str = "",
    resume_token: str | None = None,
    allow_visible: bool = True,
) -> dict:
    """Record one pause. Reuse a live request for the same link and purpose."""

    source_url = validate_auth_url(source_url)
    host = _host_of(source_url)
    for existing in list_auth_actions():
        if (
            existing.get("status") in {"pending", "verifying"}
            and existing.get("host") == host
            and existing.get("source_url") == str(source_url)
            and existing.get("purpose") == purpose
            and existing.get("allow_visible", True) == bool(allow_visible)
        ):
            return existing
    action_id = "auth-" + secrets.token_hex(8)
    now = _now()
    payload = {
        "action_id": action_id,
        "type": "authenticate",
        "status": "pending",
        "host": host,
        "source_url": str(source_url),
        "purpose": purpose,
        "reason": str(reason or "")[:400],
        "resume_token": resume_token or secrets.token_hex(16),
        "allow_visible": bool(allow_visible),
        "created_at": _iso(now),
        "updated_at": _iso(now),
        "expires_at": now + ACTION_TTL_SECONDS,
        "attempts": 0,
        "last_verification": None,
    }
    _write(_action_path(action_id), payload)
    return payload


def load_auth_action(action_id: str) -> dict | None:
    action_id = str(action_id or "").strip()
    if not valid_action_id(action_id):
        return None
    path = _action_path(action_id)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    source_url = redact_auth_result_url(str(payload.get("source_url") or ""))
    if source_url != payload.get("source_url"):
        # Older builds could persist userinfo. Scrub it on read so a legacy
        # action cannot carry credentials into status output or worker argv.
        payload["source_url"] = source_url
        try:
            _write(path, payload)
        except OSError:
            pass
    if payload.get("status") in {"pending", "verifying", "ok", "failed"} and float(
        payload.get("expires_at") or 0
    ) <= _now():
        payload["status"] = "expired"
        payload["updated_at"] = _iso()
        try:
            _write(path, payload)
        except OSError:
            pass
    return payload


def list_auth_actions(*, status: str | None = None) -> list[dict]:
    items: list[dict] = []
    for path in sorted(actions_dir().glob("auth-*.json")):
        action = load_auth_action(path.stem)
        if not action:
            continue
        if status and action.get("status") != status:
            continue
        items.append(action)
    items.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
    return items


def update_auth_action(action_id: str, **fields) -> dict | None:
    action = load_auth_action(action_id)
    if not action:
        return None
    action.update(fields)
    action["updated_at"] = _iso()
    _write(_action_path(str(action["action_id"])), action)
    return action


def resolve_resume_token(token: str) -> dict | None:
    token = str(token or "").strip()
    if not token:
        return None
    for action in list_auth_actions():
        if action.get("resume_token") == token and action.get("status") not in {"canceled", "expired"}:
            return action
    return None


def record_verification(action_id: str, verification: dict) -> dict | None:
    action = load_auth_action(action_id)
    if not action or action.get("status") in {"canceled", "expired"}:
        return action
    verification = dict(verification or {})
    verification["checked_at"] = _iso()
    usable = bool(verification.get("page_access")) and bool(
        verification.get("headless_reusable")
    )
    return update_auth_action(
        action_id,
        status="ok" if usable else "failed",
        last_verification=verification,
    )


def invalidate_actions(*, host: str | None = None, reason: str = "credentials_cleared") -> int:
    """Mark live requests unusable after their credentials were removed."""

    host = (host or "").lower()
    changed = 0
    for action in list_auth_actions():
        if action.get("status") not in {"pending", "verifying", "ok", "failed"}:
            continue
        if host and action.get("host") != host:
            continue
        update_auth_action(
            action["action_id"],
            status="canceled",
            invalidated_reason=reason,
        )
        changed += 1
    return changed


def auth_status() -> dict:
    actions = list_auth_actions()
    pending = [
        {
            "action_id": action["action_id"],
            "host": action.get("host"),
            "purpose": action.get("purpose"),
            "status": action.get("status"),
            "created_at": action.get("created_at"),
        }
        for action in actions
        if action.get("status") in {"pending", "verifying"}
    ]
    return {"pending": pending, "total": len(actions)}
