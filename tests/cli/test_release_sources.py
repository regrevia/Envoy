import json

import httpx
import pytest

from envoy_cli import local_watch, reader, replay_plan

GH = "https://api.github.com/repos/example/demo/events"
NPM = "https://registry.npmjs.org/demo"
TIME = "2026-12-30T04:53:31Z"


def event(key, tag=None):
    return {"id": str(key), "public": True, "repo": {"name": "example/demo"},
            "type": "ReleaseEvent" if tag else "PushEvent",
            "payload": {"action": "published", "release": {
                "tag_name": tag, "id": key, "published_at": TIME, "draft": False,
                "body": "must not appear"}}}


def package(*versions):
    return {"name": "demo", "versions": {v: {"name": "demo", "version": v} for v in versions},
            "time": dict.fromkeys(versions, TIME)}


@pytest.fixture
def feed(monkeypatch):
    clock = [1000]
    calls = []
    client = httpx.Client
    responses = []
    monkeypatch.setattr(local_watch.time, "time", lambda: clock[0])
    monkeypatch.setattr(reader, "_is_public_http_url", lambda *_: True)

    def handle(request):
        calls.append(request)
        data = responses.pop(0)
        return httpx.Response(200 if data else 304, json=data, headers={"ETag": '"a"', "X-Poll-Interval": "90"})

    monkeypatch.setattr(httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(handle), **kw))

    def check(url, data, **opts):
        clock[0] += 91
        responses.append(data)
        return local_watch.watch(dict(url=url, **opts))

    return check, calls, clock


def test_public_release_window_replay_gap_and_poll_interval(feed, tmp_path):
    check, calls, clock = feed
    assert replay_plan.plan({"url": GH})["kind"] == "github_release_events" and not calls
    baseline = check(GH, [event(2), event(1, "v1")])
    assert not baseline["events"] and baseline["count"] == 1
    cursor = baseline["next_cursor"]
    clock[0] += 70
    with pytest.raises(ValueError, match="Retry after"):
        local_watch.watch({"url": GH, "cursor": cursor})
    assert len(calls) == 1
    assert check(GH, None, cursor=cursor)["next_cursor"] == cursor
    assert calls[-1].headers["If-None-Match"] == '"a"'
    page = [event(5, "v3"), event(4), event(3, "v2"), event(2)]
    result = check(GH, page, cursor=cursor)
    assert [e["changes"]["version"] for e in result["events"]] == ["v2", "v3"]
    assert result["events"] == check(GH, page, cursor=cursor)["events"]
    batch = check(GH, page, cursors=[cursor, result["next_cursor"]])
    assert [len(s["events"]) for s in batch["subscriptions"]] == [2, 0]
    assert "must not appear" not in json.dumps(result)
    assert all("must not appear" not in p.read_text() for p in tmp_path.rglob("*.json"))
    with pytest.raises(ValueError, match="gap"):
        check(GH, [event(7, "v4")], cursor=cursor)


def test_public_package_versions_are_metadata_only(feed):
    check, calls, _ = feed
    assert replay_plan.plan({"url": NPM})["kind"] == "npm_versions" and not calls
    cursor = check(NPM, package("1.0.0"))["next_cursor"]
    result = check(NPM, package("1.0.0", "1.1.0"), cursor=cursor)
    assert result["events"][0]["changes"] == {"version": "1.1.0", "published_at": TIME}
    with pytest.raises(ValueError, match="Missing records"):
        check(NPM, package("1.1.0"), cursor=cursor)
    with pytest.raises(ValueError, match="scope"):
        local_watch.watch({"url": GH, "cursor": cursor})
    assert len(calls) == 3


@pytest.mark.parametrize("url,body", [(GH, [event(1), event(1)]), (GH, [{**event(1), "public": False}]),
                                      (GH, [event(1, "bad\ntag")]), (NPM, {**package("1"), "name": "other"}),
                                      (NPM, {**package("1"), "time": {}})])
def test_malformed_or_unrelated_publications_do_not_advance(feed, url, body):
    with pytest.raises(ValueError):
        feed[0](url, body)
