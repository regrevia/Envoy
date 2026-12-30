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
