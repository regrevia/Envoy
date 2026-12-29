from envoy_cli import reader


class _Response:
    def __init__(self, status, location=None):
        self.status_code = status
        self.headers = {"location": location} if location else {}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class _Client:
    def __init__(self, hops):
        self._hops = list(hops)
        self.requested = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def stream(self, _method, url, headers=None):
        self.requested.append(url)
        if not self._hops:
            return _Response(200)
        return _Response(*self._hops.pop(0))


def _patch(monkeypatch, hops):
    client = _Client(hops)
    monkeypatch.setattr(reader, "proxy_plan", lambda: [None])
    monkeypatch.setattr(reader, "_is_public_http_url", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(reader.httpx, "Client", lambda **_kwargs: client)
    return client


def test_a_share_link_resolves_to_the_video_page(monkeypatch):
    client = _patch(
        monkeypatch, [(302, "https://www.douyin.com/video/7698358547440094502")]
    )

    resolved = reader._resolve_short_video_url("https://v.douyin.com/FMui7Rt9f4Y/")

    assert resolved == "https://www.douyin.com/video/7698358547440094502"
    assert client.requested == [
        "https://v.douyin.com/FMui7Rt9f4Y/",
        "https://www.douyin.com/video/7698358547440094502",
    ]


def test_a_share_link_that_lands_on_a_feed_is_left_alone(monkeypatch):
    _patch(monkeypatch, [(302, "https://www.douyin.com/discover")])

    assert (
        reader._resolve_short_video_url("https://v.douyin.com/token/")
        == "https://v.douyin.com/token/"
    )


def test_other_hosts_are_not_probed(monkeypatch):
    probed = []
    monkeypatch.setattr(reader.httpx, "Client", lambda **_kwargs: probed.append(1))

    assert (
        reader._resolve_short_video_url("https://www.douyin.com/video/1")
        == "https://www.douyin.com/video/1"
    )
    assert probed == []


def test_a_transport_failure_keeps_the_original_link(monkeypatch):
    class _Boom:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def stream(self, *_args, **_kwargs):
            raise reader.httpx.TransportError("no route")

    monkeypatch.setattr(reader, "proxy_plan", lambda: [None])
    monkeypatch.setattr(reader.httpx, "Client", lambda **_kwargs: _Boom())

    assert (
        reader._resolve_short_video_url("https://v.douyin.com/token/")
        == "https://v.douyin.com/token/"
    )


def test_tiktok_share_urls_resolve_to_a_single_video(monkeypatch):
    canonical = "https://www.tiktok.com/@scout2015/video/6718335390845095173"
    for share in (
        "https://vm.tiktok.com/ZMexample/",
        "https://vt.tiktok.com/ZMexample/",
        "https://www.tiktok.com/t/ZMexample/",
    ):
        client = _patch(monkeypatch, [(302, canonical)])
        assert reader._resolve_short_video_url(share) == canonical
        assert client.requested == [share, canonical]


def test_tiktok_share_does_not_follow_an_off_site_redirect(monkeypatch):
    share = "https://vm.tiktok.com/ZMexample/"
    client = _patch(monkeypatch, [(302, "https://example.org/video/123")])
    assert reader._resolve_short_video_url(share) == share
    assert client.requested == [share]


def test_douyin_share_cannot_turn_recommendations_into_evidence(monkeypatch):
    from envoy_cli.browser import BrowserPage

    _patch(monkeypatch, [(302, "https://www.douyin.com/")])
    page = BrowserPage("https://www.douyin.com/", "Douyin", "Recommended",
                       '<video src="a.mp4"></video><video src="b.mp4"></video>',
                       page_video_urls=("https://cdn.example/a.mp4", "https://cdn.example/b.mp4"))
    monkeypatch.setattr(reader, "_read_with_isolated_browser", lambda *_: (page, None))
    result = reader.read_public_page(reader.ReadRequest(
        request_id="share", source={"url": "https://v.douyin.com/abc/"}
    ))
    assert result.errors[0].details["failure_kind"] == "target_unverified"
    assert not result.blocks and not result.resources and not result.material_id


def test_douyin_share_keeps_detail_and_omits_sidebar(monkeypatch):
    from envoy_cli.browser import BrowserPage

    landed = "https://www.douyin.com/note/123456789"
    _patch(monkeypatch, [(302, landed)])
    html = (
        "<title>Selected work</title><article>Text from the selected work for verification.</article>"
        "<aside>Recommended unrelated work<img src='https://other.example/ad.jpg'></aside>"
    )
    page = BrowserPage(landed, "Selected work", "Text from the selected work", html)
    monkeypatch.setattr(reader, "_read_with_isolated_browser", lambda *_: (page, None))
    monkeypatch.setattr(reader, "_fetch_html", lambda *a, **kw: (landed, html))
    result = reader.read_public_page(reader.ReadRequest(
        request_id="verified", source={"url": "https://v.douyin.com/abc/"}
    ))
    assert "Text from the selected work" in result.model_dump_json()
    assert "unrelated work" not in result.model_dump_json()
    assert "other.example" not in result.model_dump_json()
