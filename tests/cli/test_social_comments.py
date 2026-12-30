from types import SimpleNamespace

import pytest

from envoy_cli import browser, comments, reader

POST = "https://tieba.baidu.com/p/123"
STATUS = "https://weibo.com/123/AbC9"
LONG = "5040123456789123456"


def read(monkeypatch, url, rows, landed=None):
    monkeypatch.setattr(reader, "_is_public_http_url", lambda *_: True)
    page = browser.BrowserPage(landed or url, "", "正文", "", comments=rows)
    monkeypatch.setattr(reader, "_read_with_isolated_browser", lambda *_: (page, None))
    return reader.read_public_page(reader.ReadRequest(request_id="comments", source={"url": url}))


@pytest.mark.parametrize("url", [POST, STATUS, "https://example.com/p/123?pid=456",
                                  "https://weibo.com/u/123", "https://tieba.baidu.com/f?kw=abc"])
def test_ordinary_links(url):
    assert comments.target(url) is None


@pytest.mark.parametrize("url", [POST + "?pid=4#5", POST + "?cid=2", POST + "?pid=x",
                                  STATUS + "?cid=3&comment_id=4", STATUS + "?reply_id=3"])
def test_ambiguous(monkeypatch, url):
    result = read(monkeypatch, url, ())
    assert result.errors[0].details["comment_status"] == "ambiguous"


def test_tieba_anchor_and_page():
    assert comments.target(POST + "#456")["comment_id"] == "456"
    url = POST + "?pn=2&pid=456&cid=789#789"
    assert comments.target(url.replace("pn", "tracking=x&pn"))["url"] == url
    assert comments.target("https://m.weibo.cn/detail/123?cid=" + LONG)["comment_id"] == LONG


def test_wrong_post_and_missing_parent(monkeypatch):
    url = STATUS + "?cid=123&reply_id=456"
    rows = ({"id": "123", "work": "AbC9", "text": "相同"},
            {"id": "456", "work": "AbC9", "text": "相同", "parent": "999"})
    for landed, status in [(STATUS + "x", "work_mismatch"), (STATUS, "ambiguous")]:
        result = read(monkeypatch, url, rows, landed)
        assert result.errors[0].details["comment_status"] == status
    assert read(monkeypatch, POST + "#comments", ()).errors[0].details["comment_status"] == "not_visible"


def test_sina_visitor_gate():
    page = SimpleNamespace(title=lambda: "Sina Visitor System",
                           locator=lambda _: SimpleNamespace(inner_text=lambda **_: ""))
    assert browser._page_state(page)[2]
    assert reader._looks_like_access_challenge(page.title(), "")


def test_sample_is_partial_and_capture_errors_are_distinct(monkeypatch):
    url = POST + "#comments"
    row = {"work": "123", "id": "2", "text": "内容"}
    result = read(monkeypatch, url, (row,))
    assert result.result == reader.ReadResult.PARTIAL
    assert result.coverage.modalities["text"].details["visible_count"] == 1
    for rows, status in [((row, row), "ambiguous"), (({"capture_failed": True},), "capture_failed")]:
        assert read(monkeypatch, url, rows).errors[0].details["comment_status"] == status
    clipped = read(monkeypatch, POST + "#2", ({**row, "truncated": True},))
    assert clipped.result == reader.ReadResult.PARTIAL
    assert "4096" in clipped.coverage.modalities["text"].unresolved[0]


@pytest.fixture(scope="module")
def chromium():
    api = pytest.importorskip("playwright.sync_api")
    with api.sync_playwright() as playwright:
        try:
            instance = playwright.chromium.launch()
        except api.Error:
            pytest.skip("Chromium unavailable")
        yield instance
        instance.close()


@pytest.mark.parametrize("url,html", [
    (POST + "?pid=321&cid=" + LONG, """
    <div id="j_p_postlist"><div class="l_post" data-field='{"content":{"post_id":321}}'>
      <div class="d_post_content">上层文字</div>
      <div class="lzl_single_post" data-field='{"spid":5040123456789123456}'>
        <span class="lzl_content_main">回复文字</span></div></div></div>"""),
    (STATUS + "?comment_id=321&reply_id=" + LONG, """
    <div data-status-id="AbC9"><div class="list_li" comment_id="321">
      <div class="WB_text">上层文字</div>
      <div data-comment-id="5040123456789123456"><div data-comment-text>回复文字</div></div>
      <div hidden data-comment-id="321"><div data-comment-text>隐藏</div></div></div></div>
    <div data-status-id="other"><div data-comment-id="321"><div data-comment-text>推荐</div></div></div>"""),
])
def test_rendered_thread(chromium, monkeypatch, url, html):
    page = chromium.new_page()
    page.route("**/*", lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=html))
    page.goto(url)
    for link in (url, url.split("?")[0] + "#comments"):
        rows = comments.visible_comments(page, link)
        assert [row["id"] for row in rows] == ["321", LONG]
        result = read(monkeypatch, link, rows)
        assert result.result == (reader.ReadResult.READY if link == url else reader.ReadResult.PARTIAL)
        details = result.coverage.modalities["text"].details
        text = result.blocks[-1].content.text
        if link == url:
            assert details["comment_status"] == "matched"
            assert text.index("回复文字") < text.index("上层文字")
        else:
            assert details["comment_status"] == "visible_subset"
            assert f"[{LONG} → 321] 回复文字" in text
    page.close()


def test_tieba_sample_excludes_first_floor_and_caps_visible_rows(chromium):
    page = chromium.new_page()
    url = POST + "?pn=1#comments"
    body = """<div id="j_p_postlist"><div class="l_post" data-field='{"content":{"post_id":1,"post_no":1}}'>
        <div class="d_post_content">原文</div></div>""" + "".join(
        f'<div class="l_post" data-pid="{n}"><div class="d_post_content">楼层{n}</div></div>'
        for n in range(2, 62)
    ) + "</div>"
    page.route("**/*", lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=body))
    page.goto(url)
    assert comments.visible_comments(page, POST + "?pid=1") == ()
    rows = comments.visible_comments(page, url)
    assert [row["id"] for row in rows] == [str(n) for n in range(2, 52)]
    page.close()


def test_douyin_opens_one_visible_panel_and_waits_for_public_items(chromium):
    url = "https://www.douyin.com/video/123"
    page = chromium.new_page()
    try:
        page.route("**/*", lambda route: route.fulfill(content_type="text/html", body="""
        <div hidden data-e2e="comment-list"><div data-e2e="comment-item">hidden</div></div>
        <button data-e2e="feed-comment-icon" onclick="panel.hidden=!panel.hidden;
          setTimeout(()=>panel.innerHTML='<div data-e2e=comment-item>visible</div>',150)">open</button>
        <div id="panel" data-e2e="comment-list" hidden></div>
        <div data-e2e="comment-item">unrelated</div>"""))
        page.goto(url)
        locator = comments.target(url + "#comments")
        comments.open_discussion(page, locator)
        comments.open_discussion(page, locator)
        assert comments.visible_comments(page, locator["url"]) == (
            {"work": "123", "text": "visible", "excerpt": True, "truncated": False},)
        assert not comments.visible_comments(page, url + "?comment_id=123")
    finally:
        page.close()
