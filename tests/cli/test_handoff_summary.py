import pytest

from envoy_cli.mcp import _material_content_text


@pytest.mark.parametrize("result", ["partial", "blocked"])
@pytest.mark.parametrize("code", ["auth_required", "challenge_required", "cookies_required"])
def test_offer_before_host_work_or_body(result, code):
    payload = {"result": result, "errors": [{"code": code, "details": {
        "needs_user_action": {"action_id": "resume-1"}}}],
        "needs": [{"type": "host_action"}]}
    text = _material_content_text(payload, "envoy_read")
    assert "resume-1" in text.splitlines()[1]
    assert "visible" in text and "verified" in text and "cancel" in text


def test_login_button_alone_is_not_a_wall():
    text = _material_content_text({"result": "partial", "blocks": [
        {"kind": "text", "content": {"text": "Login 登录"}}]}, "envoy_read")
    assert "sign-in or verification" not in text


def test_partial_authentication_pauses_only_this_source():
    from envoy_cli import diagnosis
    payload = {"result": "partial", "needs": [{"type": "authenticate"}]}
    diagnosis.attach(payload)
    assert payload["host_policy"] == {
        "pause": "affected_source", "foreground_fallback": False,
        "open_requires_consent": True, "resume_after": "verified",
    }
    assert "visible material" in _material_content_text(payload, "envoy_read")
    public = {"result": "partial", "needs": [{"type": "inspect_image"}]}
    diagnosis.attach(public)
    assert "host_policy" not in public


def test_auth_wall_never_suggests_a_second_fetcher():
    from envoy_cli.hooks import build_prompt_context
    for url in ["https://example.com/article", "https://www.douyin.com/video/7300000000000000000"]:
        for language in ["zh", "en"]:
            text = build_prompt_context([url], host="codex", language=language)
            assert "verified" in text and "challenge_required" in text
            assert "失败再用宿主" not in text and "then fall back" not in text
    for code in ["challenge_required", "auth_required", "cookies_required"]:
        text = _material_content_text({"result": "blocked", "errors": [{"code": code}]}, "envoy_read")
        assert "own plain fetch" not in text and "visible material" in text


def test_partial_login_does_not_discard_or_deny_returned_evidence():
    from envoy_cli import diagnosis
    payload = {"result": "partial", "errors": [{"code": "auth_required"}],
               "blocks": [{"kind": "text", "content": {"text": "visible excerpt"}}]}
    assert "nothing" not in diagnosis.attach(payload)["summary"]
    assert "visible excerpt" in _material_content_text(payload, "envoy_read")
