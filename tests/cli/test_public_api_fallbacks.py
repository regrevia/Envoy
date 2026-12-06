"""Public-API fallbacks: fixed URLs, plain text, never raising."""

from __future__ import annotations

import json

import httpx
import pytest

from envoy_cli import fallbacks


@pytest.fixture(autouse=True)
def _no_ambient_proxy(monkeypatch):
    """Keep every test off the machine's real proxy unless it says otherwise."""

    monkeypatch.setattr(fallbacks, "_proxy_url", lambda: None)


def _serve(handler):
    """Point the module at a MockTransport for the duration of one test."""

    def factory() -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(handler))

    return factory


def _json(payload: dict) -> httpx.Response:
    return httpx.Response(200, json=payload)


def test_stackoverflow_question_and_top_answers_are_plain_text(monkeypatch):
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.path.endswith("/answers"):
            return _json(
                {
                    "items": [
                        {"score": 90, "is_accepted": True, "body": "<p>Use <code>asyncio</code>.</p>"},
                        {"score": 40, "body": "<p>Second best.</p>"},
                        {"score": 10, "body": "<p>Third.</p>"},
                        {"score": 1, "body": "<p>Fourth is outside the cap.</p>"},
                    ]
                }
            )
        return _json(
            {
                "items": [
                    {
                        "title": "How do I &quot;await&quot; a coroutine?",
                        "body": "<p>Question body.</p><script>alert(1)</script>",
                    }
                ]
            }
        )

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    result = fallbacks.public_api_fallback(
        "https://stackoverflow.com/questions/12345/how-to-await?answertab=votes"
    )

    assert result is not None
    assert result["backend"] == "stackexchange"
    assert result["url"] == "https://stackoverflow.com/questions/12345"
    assert "How do I \"await\" a coroutine?" in result["title"]
    text = result["text"]
    assert "Question body." in text
    assert "Use asyncio." in text
    assert "Second best." in text
    assert "Third." in text
    assert "Fourth is outside the cap." not in text
    assert "alert(1)" not in text
    assert "<p>" not in text
    assert "score 90" in text and "accepted" in text
    assert any("/questions/12345/answers" in url and "filter=withbody" in url for url in seen)


def test_stackoverflow_form_that_is_not_a_question_page(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError(f"unexpected request: {request.url}")

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    assert fallbacks.public_api_fallback("https://stackoverflow.com/questions") is None
    assert fallbacks.public_api_fallback("https://stackoverflow.com/users/12345") is None
    assert fallbacks.public_api_fallback("https://example.com/questions/12345") is None


def test_stackoverflow_network_error_is_none(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    assert fallbacks.public_api_fallback("https://stackoverflow.com/questions/12345") is None


def test_npm_package_summary_and_readme(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/left-pad"
        return _json(
            {
                "name": "left-pad",
                "description": "String left pad",
                "readme": "# left-pad\n\n```js\nleftPad('x', 2)\n```",
                "dist-tags": {"latest": "1.3.0"},
                "time": {"modified": "2024-01-01T00:00:00.000Z"},
                "versions": {f"1.{index}.0": {} for index in range(12)},
            }
        )

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    result = fallbacks.public_api_fallback("https://www.npmjs.com/package/left-pad")

    assert result is not None
    assert result["backend"] == "npm"
    assert result["url"] == "https://www.npmjs.com/package/left-pad"
    assert result["title"].startswith("left-pad")
    assert "String left pad" in result["text"]
    assert "latest: 1.3.0" in result["text"]
    assert "leftPad('x', 2)" in result["text"]
    versions_line = next(line for line in result["text"].splitlines() if line.startswith("versions:"))
    assert versions_line.count(",") == 9

    registry = fallbacks.public_api_fallback("https://registry.npmjs.org/left-pad")
    assert registry is not None
    assert registry["backend"] == "npm"
    assert "leftPad('x', 2)" in registry["text"]


def test_npm_form_that_is_not_a_package_page(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError(f"unexpected request: {request.url}")

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    assert fallbacks.public_api_fallback("https://www.npmjs.com/search?q=left-pad") is None
    assert fallbacks.public_api_fallback("https://registry.npmjs.org/") is None


def test_npm_network_error_is_none(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    assert fallbacks.public_api_fallback("https://registry.npmjs.org/left-pad") is None


def test_npm_error_status_is_none(monkeypatch):
    monkeypatch.setattr(
        fallbacks,
        "_client",
        _serve(lambda request: httpx.Response(404, json={"error": "Not found"})),
    )
    assert fallbacks.public_api_fallback("https://registry.npmjs.org/not-a-real-package-xyz") is None


def test_hacker_news_story_and_comments(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        item_id = request.url.path.rsplit("/", 1)[-1].split(".")[0]
        if item_id == "100":
            return _json(
                {
                    "id": 100,
                    "type": "story",
                    "title": "Show HN: Plain text",
                    "text": "<p>Ask body.</p>",
                    "score": 321,
                    "by": "pg",
                    "kids": [101, 102, 103, 104, 105, 106, 107],
                }
            )
        if item_id in {"101", "102", "103", "104", "105", "106"}:
            return _json({"id": int(item_id), "by": f"user{item_id}", "text": f"<p>comment {item_id}</p>"})
        return _json({"id": int(item_id), "deleted": True})

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    result = fallbacks.public_api_fallback("https://news.ycombinator.com/item?id=100")

    assert result is not None
    assert result["backend"] == "hackernews"
    assert result["url"] == "https://news.ycombinator.com/item?id=100"
    assert result["title"] == "Show HN: Plain text"
    text = result["text"]
    assert "score: 321" in text
    assert "Ask body." in text
    assert text.count("--- comment ") == 5
    assert "comment 106" not in text


def test_hacker_news_form_that_is_not_an_item_page(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError(f"unexpected request: {request.url}")

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    assert fallbacks.public_api_fallback("https://news.ycombinator.com/news") is None
    assert fallbacks.public_api_fallback("https://news.ycombinator.com/user?id=pg") is None


def test_hacker_news_network_error_is_none(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline", request=request)

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    assert fallbacks.public_api_fallback("https://news.ycombinator.com/item?id=100") is None


def test_text_is_capped(monkeypatch):
    body = "x" * 80_000

    def handler(request: httpx.Request) -> httpx.Response:
        return _json({"items": [{"title": "long", "body": body}]})

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    result = fallbacks.public_api_fallback("https://stackoverflow.com/questions/1")
    assert result is not None
    assert len(result["text"]) == fallbacks._MAX_TEXT


def test_an_unrelated_url_never_touches_the_network(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError(f"unexpected request: {request.url}")

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    assert fallbacks.public_api_fallback("https://example.com/") is None
    assert fallbacks.public_api_fallback("https://www.bilibili.com/video/av") is None
    assert fallbacks.public_api_fallback("https://book.douban.com/subject/1292052/") is None
    assert fallbacks.public_api_fallback("https://juejin.cn/post/abc") is None
    assert fallbacks.public_api_fallback("https://sspai.com/") is None
    assert fallbacks.public_api_fallback("https://www.reddit.com/r/python/comments/abc/") is None
    assert fallbacks.public_api_fallback("") is None


def test_bilibili_video_summary_and_pages(monkeypatch):
    seen: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.host, request.url.path))
        if request.url.host in {"b23.tv", "bili2233.cn"}:
            return httpx.Response(302, headers={"location": "https://www.bilibili.com/video/BV1GJ411x7h7"})
        return _json(
            {
                "code": 0,
                "message": "OK",
                "data": {
                    "bvid": "BV1GJ411x7h7",
                    "title": "Never Gonna Give You Up",
                    "desc": "Official MV",
                    "pubdate": 1577835803,
                    "owner": {"name": "Sony Music"},
                    "stat": {"view": 107725304, "danmaku": 151306},
                    "pages": [
                        {"page": 1, "part": "Official MV", "duration": 213},
                        {"page": 2, "part": "Behind the scenes", "duration": 75},
                    ],
                },
            }
        )

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    result = fallbacks.public_api_fallback("https://www.bilibili.com/video/BV1GJ411x7h7?spm_id_from=1")

    assert result is not None
    assert result["backend"] == "bilibili"
    assert result["url"] == "https://www.bilibili.com/video/BV1GJ411x7h7"
    assert result["title"] == "Never Gonna Give You Up"
    text = result["text"]
    assert "UP: Sony Music" in text
    assert "107725304 views" in text and "151306 danmaku" in text
    assert "Official MV" in text
    assert "P2 Behind the scenes (1:15)" in text

    short = fallbacks.public_api_fallback("https://b23.tv/abc123")
    assert short is not None and short["url"] == "https://www.bilibili.com/video/BV1GJ411x7h7"
    assert ("b23.tv", "/abc123") in seen

    alias = fallbacks.public_api_fallback("https://bili2233.cn/abc123")
    assert alias is not None and alias["url"] == "https://www.bilibili.com/video/BV1GJ411x7h7"
    assert ("bili2233.cn", "/abc123") in seen


def test_bilibili_av_ids_and_share_aliases_use_the_aid_query(monkeypatch):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.host in {"b23.tv", "bili2233.cn"}:
            return httpx.Response(
                302, headers={"location": "https://www.bilibili.com/video/av170001"}
            )
        assert request.url.host == "api.bilibili.com"
        assert request.url.params["aid"] == "170001"
        assert "bvid" not in request.url.params
        return _json({"code": 0, "data": {"aid": 170001, "title": "AV video", "pages": []}})

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    for url in (
        "https://www.bilibili.com/video/av170001",
        "https://m.bilibili.com/video/av170001",
        "https://b23.tv/av170001",
        "https://bili2233.cn/av170001",
    ):
        result = fallbacks.public_api_fallback(url)
        assert result is not None, url
        assert result["backend"] == "bilibili"
        assert result["url"] == "https://www.bilibili.com/video/av170001"
        assert result["title"] == "AV video"
    assert seen.count("https://bili2233.cn/av170001") == 1
    assert seen.count("https://b23.tv/av170001") == 1


def test_bilibili_form_that_is_not_a_video_page(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError(f"unexpected request: {request.url}")

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    assert fallbacks.public_api_fallback("https://www.bilibili.com/") is None
    assert fallbacks.public_api_fallback("https://space.bilibili.com/12345") is None
    assert fallbacks.public_api_fallback("https://www.bilibili.com/video/BVbad") is None


def test_bilibili_network_error_is_none(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("no route", request=request)

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    assert fallbacks.public_api_fallback("https://www.bilibili.com/video/BV1GJ411x7h7") is None


def test_bilibili_api_error_payload_is_none(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return _json({"code": -404, "message": "啥都木有", "data": None})

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    assert fallbacks.public_api_fallback("https://www.bilibili.com/video/BV1GJ411x7h7") is None


def test_douban_movie_summary(monkeypatch):
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append({"path": request.url.path, "referer": request.headers.get("referer")})
        return _json(
            {
                "id": "1292052",
                "title": "The Shawshank Redemption",
                "original_title": "The Shawshank Redemption",
                "year": "1994",
                "rating": {"value": 9.7, "count": 3353644},
                "directors": [{"name": "Frank Darabont"}],
                "actors": [{"name": "Tim Robbins"}, {"name": "Morgan Freeman"}],
                "genres": ["Drama", "Crime"],
                "durations": ["142 minutes"],
                "intro": "A banker is sentenced to life in Shawshank prison.",
            }
        )

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    result = fallbacks.public_api_fallback("https://movie.douban.com/subject/1292052/")

    assert result is not None
    assert result["backend"] == "douban"
    assert result["url"] == "https://movie.douban.com/subject/1292052/"
    assert result["title"] == "The Shawshank Redemption (1994)"
    text = result["text"]
    assert "rating: 9.7/10 from 3353644 ratings" in text
    assert "directors: Frank Darabont" in text
    assert "cast: Tim Robbins, Morgan Freeman" in text
    assert "A banker is sentenced to life" in text
    assert seen == [
        {"path": "/rexxar/api/v2/movie/1292052", "referer": "https://m.douban.com/"}
    ]


def test_douban_form_that_is_not_a_movie_page(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError(f"unexpected request: {request.url}")

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    assert fallbacks.public_api_fallback("https://movie.douban.com/") is None
    assert fallbacks.public_api_fallback("https://movie.douban.com/subject/abc/") is None
    assert fallbacks.public_api_fallback("https://book.douban.com/subject/1292052/") is None


def test_douban_network_error_is_none(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    assert fallbacks.public_api_fallback("https://movie.douban.com/subject/1292052/") is None


def test_douban_blocked_response_is_none(monkeypatch):
    monkeypatch.setattr(
        fallbacks,
        "_client",
        _serve(lambda request: httpx.Response(403, json={"msg": "login required"})),
    )
    assert fallbacks.public_api_fallback("https://movie.douban.com/subject/1292052/") is None


def test_juejin_article_summary(monkeypatch):
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append({"method": request.method, "path": request.url.path, "body": request.content.decode()})
        return _json(
            {
                "err_no": 0,
                "err_msg": "success",
                "data": {
                    "article_info": {
                        "title": "Cursor to Codex",
                        "content": "",
                        "mark_content": "# Heading\n\n![image](https://x/y.png)\n\nBody text.",
                        "ctime": "1778379468",
                    },
                    "author_user_info": {"user_name": "deep"},
                    "tags": [{"tag_name": "AI"}],
                },
            }
        )

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    result = fallbacks.public_api_fallback("https://juejin.cn/post/7637856870833635343")

    assert result is not None
    assert result["backend"] == "juejin"
    assert result["url"] == "https://juejin.cn/post/7637856870833635343"
    assert result["title"] == "Cursor to Codex"
    text = result["text"]
    assert "author: deep" in text
    assert "tags: AI" in text
    assert "Body text." in text and "Heading" in text
    assert "x/y.png" not in text
    assert seen[0]["method"] == "POST"
    body = json.loads(seen[0]["body"])
    assert body == {"article_id": "7637856870833635343", "client_type": 2608}


def test_juejin_form_that_is_not_an_article_page(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError(f"unexpected request: {request.url}")

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    assert fallbacks.public_api_fallback("https://juejin.cn/") is None
    assert fallbacks.public_api_fallback("https://juejin.cn/post/abc") is None
    assert fallbacks.public_api_fallback("https://juejin.cn/user/1204720475313342") is None


def test_juejin_network_error_is_none(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline", request=request)

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    assert fallbacks.public_api_fallback("https://juejin.cn/post/7637856870833635343") is None


def test_juejin_api_error_payload_is_none(monkeypatch):
    monkeypatch.setattr(
        fallbacks,
        "_client",
        _serve(lambda request: _json({"err_no": 2, "err_msg": "参数错误", "data": None})),
    )
    assert fallbacks.public_api_fallback("https://juejin.cn/post/7637856870833635343") is None


def test_sspai_article_summary(monkeypatch):
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return _json(
            {
                "error": 0,
                "msg": "",
                "data": {
                    "id": 117529,
                    "title": "App picks",
                    "released_time": 1793009866,
                    "author": {"nickname": "sspai editors"},
                    "tags": [{"title": "apps"}],
                    "body": "<p>First <b>paragraph</b>.</p><p>Second.</p>",
                },
            }
        )

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    result = fallbacks.public_api_fallback("https://sspai.com/post/117529")

    assert result is not None
    assert result["backend"] == "sspai"
    assert result["url"] == "https://sspai.com/post/117529"
    assert result["title"] == "App picks"
    text = result["text"]
    assert "author: sspai editors" in text
    assert "tags: apps" in text
    assert "First paragraph." in text and "Second." in text
    assert "<b>" not in text
    assert "id=117529" in seen[0]


def test_sspai_form_that_is_not_an_article_page(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError(f"unexpected request: {request.url}")

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    assert fallbacks.public_api_fallback("https://sspai.com/") is None
    assert fallbacks.public_api_fallback("https://sspai.com/post/abc") is None
    assert fallbacks.public_api_fallback("https://sspai.com/u/ee0vj778/updates") is None


def test_sspai_network_error_is_none(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.RemoteProtocolError("reset", request=request)

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    assert fallbacks.public_api_fallback("https://sspai.com/post/117529") is None


def test_sspai_missing_article_is_none(monkeypatch):
    monkeypatch.setattr(
        fallbacks,
        "_client",
        _serve(lambda request: _json({"error": 1000, "msg": "文章数据不存在", "data": None})),
    )
    assert fallbacks.public_api_fallback("https://sspai.com/post/999999999") is None


def test_connection_error_retries_through_proxy(monkeypatch):
    calls: list[str] = []
    proxied: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        raise httpx.ConnectTimeout("direct route blocked", request=request)

    def proxied_handler(request: httpx.Request) -> httpx.Response:
        proxied.append(str(request.url))
        return _json(
            {
                "code": 0,
                "data": {
                    "bvid": "BV1GJ411x7h7",
                    "title": "Retried",
                    "owner": {"name": "UP"},
                    "stat": {"view": 1, "danmaku": 0},
                    "pages": [{"page": 1, "part": "Only", "duration": 60}],
                },
            }
        )

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    monkeypatch.setattr(
        fallbacks, "_proxy_url", lambda: "http://proxy.invalid:8080"
    )
    monkeypatch.setattr(fallbacks, "_proxy_client", lambda proxy: _serve(proxied_handler)())

    result = fallbacks.public_api_fallback("https://www.bilibili.com/video/BV1GJ411x7h7")

    assert result is not None and result["title"] == "Retried"
    assert len(calls) == 1 and len(proxied) == 1


def test_http_status_error_does_not_retry(monkeypatch):
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(403, json={"msg": "forbidden"})

    def no_proxy(proxy: str):  # pragma: no cover
        raise AssertionError("a 403 must not be retried through a proxy")

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    monkeypatch.setattr(fallbacks, "_proxy_url", lambda: "http://proxy.invalid:8080")
    monkeypatch.setattr(fallbacks, "_proxy_client", no_proxy)

    assert fallbacks.public_api_fallback("https://www.bilibili.com/video/BV1GJ411x7h7") is None
    assert len(calls) == 1


def test_connection_error_without_proxy_is_not_retried(monkeypatch):
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        raise httpx.ConnectError("offline", request=request)

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    monkeypatch.setattr(fallbacks, "_proxy_url", lambda: None)

    assert fallbacks.public_api_fallback("https://www.bilibili.com/video/BV1GJ411x7h7") is None
    assert len(calls) == 1


def test_vimeo_page_answers_from_its_oembed_endpoint(monkeypatch):
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return _json(
            {
                "title": "The New Vimeo Player",
                "description": "A short <b>demo</b> clip.",
                "author_name": "Vimeo",
                "duration": 62,
            }
        )

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    result = fallbacks.public_api_fallback("https://vimeo.com/76979871?s=1")

    assert result is not None
    assert result["backend"] == "vimeo"
    assert result["title"] == "The New Vimeo Player"
    assert result["url"] == "https://vimeo.com/76979871"
    assert "demo clip" in result["text"]
    assert "作者：Vimeo" in result["text"]
    assert "时长：1:02" in result["text"]
    assert "api/oembed.json" in seen[0]
    assert "vimeo.com%2F76979871" in seen[0]


def test_vimeo_page_without_metadata_text_does_not_win(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return _json({"author_name": "Someone"})

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))

    assert fallbacks.public_api_fallback("https://vimeo.com/76979871") is None


def test_fallback_title_block_is_not_split_into_characters(monkeypatch):
    """_clean_text takes a list; a bare string used to be joined per character."""

    from envoy_core.schemas.read_v1 import ReadRequest

    from envoy_cli import reader

    def handler(request: httpx.Request) -> httpx.Response:
        return _json({"title": "The New Vimeo Player", "duration": 62})

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    url = "https://vimeo.com/76979871"
    fallback = fallbacks.public_api_fallback(url)
    request = ReadRequest.model_validate(
        {
            "protocol_version": "envoy.read/1",
            "request_id": "title-1",
            "source": {"url": url},
            "goal": "what is this",
        }
    )

    response = reader._public_api_fallback_response(request, url, fallback)

    assert response.blocks[0].content.text == "The New Vimeo Player"


def test_x_status_reads_the_public_oembed_answer(monkeypatch):
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return _json(
            {
                "url": "https://x.com/github/status/1946985970777157770",
                "author_name": "GitHub",
                "author_url": "https://x.com/github",
                "html": (
                    '<blockquote class="twitter-tweet"><p lang="en" dir="ltr">'
                    "The Git project announced 7 new security vulnerabilities."
                    ' <a href="https://t.co/3dXIFpNFoB">https://t.co/3dXIFpNFoB</a>'
                    "</p>&mdash; GitHub (@github) <a href=\"x\">July 20, 2025</a>"
                    "</blockquote>"
                ),
            }
        )

    monkeypatch.setattr(fallbacks, "_client", _serve(handler))
    url = "https://x.com/github/status/1946985970777157770"
    fallback = fallbacks.public_api_fallback(url)

    assert fallbacks.route_backend(url) == "x"
    assert fallback["backend"] == "x"
    assert "7 new security vulnerabilities" in fallback["text"]
    assert "@github" in fallback["text"]
    assert fallback["title"] == "GitHub"
    # A post is often one sentence, so the backend declares its own low floor.
    assert fallback["min_chars"] == 1
    assert seen and "publish.x.com/oembed" in seen[0]
    assert "omit_script=1" in seen[0]


def test_x_twitter_host_reads_the_same_post(monkeypatch):
    monkeypatch.setattr(
        fallbacks,
        "_client",
        _serve(
            lambda request: _json(
                {
                    "url": "https://x.com/jack/status/20",
                    "author_name": "jack",
                    "author_url": "https://x.com/jack",
                    "html": '<blockquote class="twitter-tweet"><p lang="en" dir="ltr">'
                    "just setting up my twttr</p>&mdash; jack (@jack)</blockquote>",
                }
            )
        ),
    )

    fallback = fallbacks.public_api_fallback("https://twitter.com/jack/status/20")

    assert fallback["backend"] == "x"
    assert "just setting up my twttr" in fallback["text"]


def test_the_oembed_attribution_footer_is_dropped_from_the_body(monkeypatch):
    monkeypatch.setattr(
        fallbacks,
        "_client",
        _serve(
            lambda request: _json(
                {
                    "url": "https://x.com/jack/status/21",
                    "author_name": "Biz Stone",
                    "author_url": "https://x.com/biz",
                    "html": '<blockquote class="twitter-tweet"><p lang="en" dir="ltr">'
                    "just setting up my twttr</p>&mdash; Biz Stone (@biz) "
                    '<a href="https://x.com/biz/status/21">March 21, 2006</a>'
                    "</blockquote>",
                }
            )
        ),
    )

    fallback = fallbacks.public_api_fallback("https://x.com/jack/status/21")

    # The byline already names the author; repeating it at the end reads as
    # part of the post.
    assert "just setting up my twttr" in fallback["text"]
    assert "March 21, 2006" not in fallback["text"]
    assert "@biz" in fallback["text"]
    assert fallback["text"].count("@biz") == 1


def test_a_dash_inside_the_post_survives(monkeypatch):
    quoted = "Shipping today &mdash; and not a day sooner"
    monkeypatch.setattr(
        fallbacks,
        "_client",
        _serve(
            lambda request: _json(
                {
                    "url": "https://x.com/github/status/1946985970777157770",
                    "author_name": "GitHub",
                    "author_url": "https://x.com/github",
                    "html": '<blockquote class="twitter-tweet"><p lang="en" dir="ltr">'
                    + quoted
                    + '</p>&mdash; GitHub (@github) <a href="x">July 20, 2025</a>'
                    "</blockquote>",
                }
            )
        ),
    )

    fallback = fallbacks.public_api_fallback(
        "https://x.com/github/status/1946985970777157770"
    )

    # Only the trailing attribution goes; a dash in the post itself stays.
    assert "Shipping today" in fallback["text"]
    assert "not a day sooner" in fallback["text"]


def test_a_post_that_is_not_public_reports_source_unavailable(monkeypatch):
    monkeypatch.setattr(
        fallbacks,
        "_client",
        _serve(lambda request: httpx.Response(404, text="<title>X / ?</title>")),
    )

    outcome = fallbacks.public_api_fallback_outcome(
        "https://x.com/jack/status/24", max_work_seconds=10
    )

    assert not isinstance(outcome, dict)
    assert outcome.code is fallbacks.ErrorCode.SOURCE_UNAVAILABLE
    assert outcome.retryable is False
    # A login shell must not be reported as an empty post.
    assert outcome.code is not fallbacks.ErrorCode.EMPTY_CONTENT


def test_a_profile_is_not_a_post_and_stays_unsupported():
    from envoy_cli import platforms

    assert platforms.read_support_verdict("https://x.com/OpenAI") == "unsupported"
    assert (
        platforms.read_support_verdict("https://x.com/OpenAI/status/123") == "supported"
    )
    assert fallbacks.route_backend("https://x.com/OpenAI") is None
