"""Every failed read names what kind of failure it was and what fixes it.

The host has one question after a failed read: what do I do next? An error code
answers "what went wrong inside Envoy", which is not the same thing -- a rate
limit and a sign-in wall both arrive as "not the page", and only one of them
yields to a session. These tests pin the classification, the next step it
carries, and that the two surfaces a host reads (the tool text and the JSON
payload) say the same thing.
"""

from __future__ import annotations

import json
import types

from envoy_cli import diagnosis, mcp, reader
from envoy_core.schemas.read_v1 import ErrorCode, ReadRequest


def _request(url: str) -> ReadRequest:
    return ReadRequest.model_validate({
        "request_id": "diagnosis-1",
        "source": {"kind": "auto", "url": url},
        "goal": "read this page",
        "budget": {"max_work_seconds": 5},
    })


def _offline(monkeypatch, html: str, *, browser=None):
    monkeypatch.setattr(reader, "_is_public_http_url", lambda *a, **k: True)
    monkeypatch.setattr(reader, "_should_read_media_first", lambda *a, **k: False)
    monkeypatch.setattr(reader, "_url_is_video_page", lambda *a, **k: False)
    monkeypatch.setattr(reader, "fetch_feed", lambda *a, **k: None)
    monkeypatch.setattr(reader, "public_api_fallback", lambda *a, **k: None)
    monkeypatch.setattr(reader, "explicit_proxy", lambda: None)
    monkeypatch.setattr(reader, "detected_proxy", lambda: None)
    monkeypatch.setattr(
        reader,
        "_read_with_isolated_browser",
        browser or (lambda *a, **k: (None, None)),
    )
    monkeypatch.setattr(
        reader,
        "_fetch_html",
        lambda url, *a, **k: (url, html),
    )


def test_every_error_code_resolves_to_one_of_the_known_kinds():
    """A code without a kind is a failure the host cannot act on."""
    assert set(diagnosis.FAILURE_KINDS) == {
        item.kind for item in diagnosis._DIAGNOSES.values()
    }
    unmapped = []
    for code in ErrorCode:
        failure = diagnosis.diagnose(code)
        assert failure.kind in diagnosis.FAILURE_KINDS
        assert failure.summary
        assert failure.next_step
        if failure.kind == diagnosis.UNKNOWN:
            unmapped.append(code.value)
    assert unmapped == ["invalid_request"]
    assert diagnosis.diagnose(ErrorCode.INVALID_REQUEST).kind == diagnosis.UNKNOWN


def test_an_explicit_failure_kind_wins_over_the_error_code():
    """`challenge_required` covers both a captcha and an egress rate limit."""
    explicit = diagnosis.diagnose(
        ErrorCode.CHALLENGE_REQUIRED, {"failure_kind": "source_blocked"}
    )
    assert explicit.kind == diagnosis.SOURCE_BLOCKED
    assert explicit.retryable is True
    assert "sign-in does not lift this" in explicit.next_step

    default = diagnosis.diagnose(ErrorCode.CHALLENGE_REQUIRED)
    assert default.kind == diagnosis.LOGIN_REQUIRED
    assert "envoy_auth" in default.next_step


def test_an_empty_body_with_a_handoff_is_dynamic_content():
    """The same empty body means different things with and without a session."""
    with_action = diagnosis.diagnose(
        ErrorCode.EMPTY_CONTENT,
        {"needs_user_action": {"kind": "login_or_verification", "action_id": "auth-1"}},
    )
    assert with_action.kind == diagnosis.DYNAMIC_CONTENT
    assert with_action.needs_user_action is True

    without_action = diagnosis.diagnose(ErrorCode.EMPTY_CONTENT, {})
    assert without_action.kind == diagnosis.EMPTY_DOCUMENT
    assert "plain fetch" in without_action.next_step


def test_a_missing_capability_names_the_command_that_installs_it():
    failure = diagnosis.diagnose(
        ErrorCode.MISSING_CAPABILITY,
        {"needs_user_action": {"command": "envoy browser setup"}},
    )
    assert failure.kind == diagnosis.CAPABILITY_MISSING
    assert "envoy browser setup" in failure.next_step


def test_a_blocked_payload_offers_the_takeover_without_digging(monkeypatch):
    """The one actionable thing must not be reachable only through `errors[0]`."""
    url = "https://www.xiaohongshu.com/explore/0123456789abcdef"
    _offline(
        monkeypatch,
        '<html><head><title>小红书</title></head><body><div id="app"></div></body></html>',
    )

    response = reader._read_public_page_once(_request(url))
    payload = mcp._read_payload(response)
    action = payload["needs_user_action"]

    assert action["action_id"] == payload["needs"][0]["action_id"]
    assert action["resume_token"]
    assert action["requires_human"] is True
    assert action["open_command"].endswith(action["action_id"])
    assert action["verify_command"].endswith(action["action_id"])
    # Every route offered is something a human does, not a command the model
    # should run behind their back.
    assert [option["action"] for option in action["options"]] == [
        "in_chat_sign_in",
        "human_sign_in",
    ]
    assert all(option["requires_human"] is True for option in action["options"])

    text = mcp._material_content_text(payload, "envoy_read", types.SimpleNamespace(max_chars=4000))
    assert f"next: {payload['diagnosis']['next_step']}" in text


def test_a_platform_shell_reaches_the_host_with_a_diagnosis(monkeypatch):
    """The XHS empty shell: blocked, attributed, and with a next step in the text."""
    url = "https://www.xiaohongshu.com/explore/0123456789abcdef"
    _offline(
        monkeypatch,
        '<html><head><title>小红书</title></head><body><div id="app"></div></body></html>',
    )

    response = reader._read_public_page_once(_request(url))
    payload = mcp._read_payload(response)
    failure = payload["diagnosis"]

    assert payload["result"] == "blocked"
    assert failure["kind"] == diagnosis.DYNAMIC_CONTENT
    assert failure["needs_user_action"] is True
    assert "envoy_auth" in failure["next_step"]

    text = mcp._material_content_text(payload, "envoy_read", types.SimpleNamespace(max_chars=4000))
    assert "next: sign the user in once with envoy_auth" in text


def test_a_plain_empty_page_stays_empty_document(monkeypatch):
    _offline(monkeypatch, "<html><head><title>Blank</title></head><body></body></html>")

    response = reader._read_public_page_once(_request("https://example.com/blank"))
    payload = mcp._read_payload(response)
    failure = payload["diagnosis"]

    assert failure["kind"] == diagnosis.EMPTY_DOCUMENT
    assert failure["needs_user_action"] is False
    assert "plain fetch" in failure["next_step"]

    text = mcp._material_content_text(payload, "envoy_read", types.SimpleNamespace(max_chars=4000))
    assert "why: " in text
    assert "take it with your own plain fetch" in text


def test_a_rate_limit_page_is_source_blocked_not_a_sign_in(monkeypatch):
    """Signing in after "too many requests" wastes the one step the host has."""
    _offline(
        monkeypatch,
        "<html><head><title>访问过于频繁</title></head><body>"
        "<p>请求过于频繁，请稍后再试</p></body></html>",
    )

    response = reader._read_public_page_once(_request("https://www.xiaohongshu.com/explore/abc"))
    payload = mcp._read_payload(response)
    failure = payload["diagnosis"]

    assert payload["result"] == "blocked"
    assert failure["kind"] == diagnosis.SOURCE_BLOCKED
    assert failure["retryable"] is True
    assert "sign-in does not lift this" in failure["next_step"]
    # The code this refusal carries still says "challenge", but a session cannot
    # clear a rate limit, so no sign-in step may reach the host.
    assert payload.get("needs_user_action") is None
    assert payload.get("needs") is None
    # A human still has to act (change exit, come back later) -- but not by
    # signing in, which is exactly what the code alone would have suggested.
    assert payload["errors"][0]["action_required"] is True

    text = mcp._material_content_text(payload, "envoy_read", types.SimpleNamespace(max_chars=4000))
    assert f"next: {failure['next_step']}" in text
    assert "envoy_auth" not in text


def test_a_marketplace_risk_control_shell_is_a_block_not_a_thin_item(monkeypatch):
    """The shell a throttled Xianyu or JD request gets reads as a real page.

    It has a title and a sentence, so nothing downstream calls it empty -- and
    reporting it as partial content says an item was read that never loaded.
    """

    _offline(
        monkeypatch,
        "<html><head><title>闲鱼</title></head><body>"
        "<p>网络不见了</p><p>亲，小闲鱼暂时没有推荐～</p></body></html>",
    )

    response = reader._read_public_page_once(
        _request("https://www.goofish.com/item?id=800000000000")
    )
    payload = mcp._read_payload(response)
    failure = payload["diagnosis"]

    assert payload["result"] == "blocked"
    assert failure["kind"] == diagnosis.SOURCE_BLOCKED
    assert failure["retryable"] is True
    # A session does not lift a risk-control shell, so no sign-in step may reach
    # the host even though the code this refusal carries is "challenge".
    assert payload.get("needs_user_action") is None
    assert payload.get("needs") is None


def test_the_same_wording_on_an_ordinary_site_is_not_a_marketplace_block(monkeypatch):
    """"请稍后重试" is ordinary copy; only the marketplace hosts make it a refusal."""

    html = (
        "<html><head><title>Status</title></head><body>"
        "<p>请稍后重试</p>"
        + "<p>" + ("The service is briefly unavailable while we deploy. " * 12) + "</p>"
        + "</body></html>"
    )
    _offline(monkeypatch, html)

    response = reader._read_public_page_once(_request("https://example.com/status"))
    payload = mcp._read_payload(response)

    assert payload["result"] != "blocked"
    assert not reader._challenge_suggests_marketplace_block(
        "https://example.com/status", "Status", "请稍后重试"
    )


def test_a_marketplace_item_that_really_loaded_is_not_a_block():
    """The wording check must never fire on a page that carries the listing."""

    assert not reader._challenge_suggests_marketplace_block(
        "https://www.goofish.com/item?id=123456789",
        "闲鱼 - 商品详情",
        "Ninebot 平衡车 九成新，同城自提，价格可小刀。" * 8,
    )
    assert not reader._challenge_suggests_marketplace_block(
        "https://www.goofish.com/item?id=123456789",
        "闲鱼 - 商品详情",
        "二手小说，九成新，标价 20 元。",
        headings=[{"text": "非法访问"}],
    )


def test_a_marketplace_sign_in_wall_says_the_sign_in_page_is_not_the_page():
    """Taobao answers a signed-out item with its own sign-in host.

    The generic handoff talks about a player and a video, which is not what was
    asked for: the landing page is the sign-in form itself, so the only step is
    to sign in and read the same link again.
    """
    market = reader._login_user_action("https://login.taobao.com/havanaone/login/login.htm")
    ordinary = reader._login_user_action("https://example.com/some/page")

    assert market["host"] == "login.taobao.com"
    assert "signed-out read" in market["question"]
    assert market["question"] != ordinary["question"]
    assert "player" not in market["question"]
    assert market["requires_human"] is True


def test_a_jd_risk_control_host_counts_as_the_marketplace_sign_in():
    """The JD 403 page lives on a subdomain of jd.com, not on item.jd.com."""
    action = reader._login_user_action("https://pc-frequent-pro.pf.jd.com/?from=pc_item&reason=403")

    assert "signed-out read" in action["question"]


def test_cli_stdout_lifts_the_handoff_and_the_diagnosis(monkeypatch, tmp_path, capsys):
    """A caller outside the MCP bridge must not have to dig in `errors[0].details`."""
    from envoy_cli import cli
    from envoy_cli.reader import PublicPageError

    request = _request("https://www.xiaohongshu.com/explore/0123456789abcdef")
    request_path = tmp_path / "request.json"
    request_path.write_text(request.model_dump_json(), encoding="utf-8")

    action = reader._login_user_action(request.source.url)
    error = PublicPageError(
        "xiaohongshu.com served an empty shell instead of the page",
        code=ErrorCode.EMPTY_CONTENT,
        details={"needs_user_action": action, "material_id": "material-1"},
    )

    def raise_error(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(cli, "read_public_page", raise_error)

    exit_code = cli.main(["read", "--request-json", str(request_path)])
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])

    assert exit_code == 2
    assert payload["result"] == "blocked"
    assert payload["needs_user_action"]["action_id"] == action["action_id"]
    assert payload["material_id"] == "material-1"
    assert payload["diagnosis"]["kind"] == diagnosis.DYNAMIC_CONTENT


def test_a_dead_request_id_answers_with_the_transport_diagnosis():
    """The failure the host cannot attribute: it is Envoy's, not the source's."""
    message = {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {}}
    session = mcp.MCPProtocolSession()

    def boom(*_args, **_kwargs):
        raise RuntimeError("reader exploded")

    original = mcp.handle_message
    mcp.handle_message = boom
    try:
        first = mcp._dispatch_message(message, session, "core")
        second = mcp._dispatch_message(message, session, "core")
    finally:
        mcp.handle_message = original

    for response in (first, second):
        assert response["error"]["code"] == -32603
        assert response["error"]["data"]["diagnosis"]["kind"] == diagnosis.TRANSPORT_CLOSED
        assert response["error"]["data"]["retry_with_same_id"] is True
    assert "Send the same id again" in second["error"]["message"]


def test_an_unknown_kind_still_yields_a_usable_answer():
    failure = diagnosis.diagnose("some_future_code", {}, "unexpected payload")
    assert failure.kind == diagnosis.UNKNOWN
    assert "unexpected payload" in failure.summary
    assert failure.next_step


def test_goofish_access_notice_in_a_heading_is_not_read_as_a_listing(monkeypatch):
    from envoy_cli.browser import BrowserPage

    share = "https://m.tb.cn/h.example"
    landing = "https://h5.m.goofish.com/item?itemId=1104298365154&token=hidden"
    html = (
        "<title>闲鱼</title><h1>非法访问</h1>"
        "<p>为了保障您的体验，请使用正常浏览器访问闲鱼~</p>"
        "<nav>首页 手机数码 推荐分类</nav>"
    )
    page = BrowserPage(url=landing, title="闲鱼", text="", html=html)
    _offline(monkeypatch, "<title>闲鱼分享</title><p>正在跳转</p>", browser=lambda *a, **k: (page, None))

    payload = mcp._read_payload(reader._read_public_page_once(_request(share)))

    assert payload["result"] == "blocked"
    assert not payload.get("blocks")
    assert payload["diagnosis"]["kind"] == "source_blocked"
    assert not payload.get("needs_user_action")
    error = payload["errors"][0]
    assert not error.get("action_required")
    assert error["details"]["final_url"] == "https://h5.m.goofish.com/item"
    assert error["details"]["final_page_kind"] == "marketplace_access_notice"
    assert error["details"]["browser_attempted"] is True
    assert error["details"]["reader"] == "isolated_chromium"


def test_goofish_item_navigation_shell_is_not_evidence_of_a_login_wall(monkeypatch):
    from envoy_cli.browser import BrowserPage

    url = "https://www.goofish.com/item?id=1104298365154"
    title = "闲鱼 - 闲不住？上闲鱼！"
    html = f"<title>{title}</title><div><p>登录</p><p>搜索</p><p>消息</p></div><section>猜你喜欢 手机数码</section>"
    page = BrowserPage(url=url, title=title, text="", html=html)
    _offline(monkeypatch, html, browser=lambda *a, **k: (page, None))

    payload = mcp._read_payload(reader._read_public_page_once(_request(url)))

    assert payload["result"] == "blocked"
    assert not payload.get("blocks")
    assert not payload.get("needs_user_action")
    error = payload["errors"][0]
    assert error["code"] == "source_unavailable"
    assert error["details"]["final_page_kind"] == "marketplace_shell"
    assert error["details"]["browser_attempted"] is True


def test_goofish_listing_content_can_coexist_with_the_site_navigation(monkeypatch):
    url = "https://www.goofish.com/item?id=1104298365154"
    html = (
        "<title>闲鱼 - 闲不住？上闲鱼！</title>"
        "<div><p>登录</p><p>搜索</p><p>消息</p></div>"
        "<h1>二手显示器</h1><p>标价 380 元，屏幕正常，支持同城自提。</p>"
        "<aside>猜你喜欢 手机数码</aside>"
    )
    _offline(monkeypatch, html)

    response = reader._read_public_page_once(_request(url))
    assert response.result.value in {"ready", "partial"}
    assert any("380 元" in str(block.content) for block in response.blocks)
