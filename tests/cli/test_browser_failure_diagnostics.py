"""A refusal must say which page the browser landed on, not only that it failed.

Two refusals arrive as "no page": a site that redirects a signed-out visit to
its own sign-in route, and a site whose edge refuses this network exit. Only the
first one yields to a sign-in, so the code alone sent the host after the wrong
fix. The browser records what it observed, and these tests pin that the record
reaches the refusal instead of staying on the exception.
"""

from __future__ import annotations

import pytest

from envoy_cli import browser, reader
from envoy_cli import diagnosis
from envoy_core.schemas.read_v1 import ReadRequest


def _sign_in_wall_fetch(*_args, **_kwargs):
    """The static fetch is served the wall, so the browser is the second opinion."""

    raise reader.PublicPageError(
        "The source answered with a sign-in form", reader.ErrorCode.AUTH_REQUIRED
    )


def _request(url: str) -> ReadRequest:
    return ReadRequest.model_validate(
        {
            "protocol_version": "envoy.read/1",
            "request_id": "diagnostics-1",
            "source": {"url": url},
            "goal": "what is on this page",
            "budget": {"max_work_seconds": 30},
        }
    )


def test_diagnostics_carry_only_what_was_observed():
    """A transport failure observed no page, so it reports no page fields."""

    transport = browser.BrowserReadError(
        "Page.goto: net::ERR_CONNECTION_CLOSED", failure_kind="network_error"
    )
    assert transport.diagnostics == {"failure_kind": "network_error"}

    landed = browser.BrowserReadError(
        "The site redirected this link to its own sign-in page",
        final_url="https://www.example.com/login",
        page_kind="login_page",
        failure_kind="login_required",
    )
    assert landed.diagnostics == {
        "failure_kind": "login_required",
        "final_url": "https://www.example.com/login",
        "final_page_kind": "login_page",
    }


def test_details_merge_keeps_the_declared_kind():
    """A branch that already knows the kind does not get it overwritten."""

    error = browser.BrowserReadError(
        "refused",
        final_url="https://www.example.com/blocked",
        page_kind="platform_page",
        failure_kind="login_required",
    )
    merged = reader._browser_failure_details(
        error, {"failure_kind": diagnosis.SOURCE_BLOCKED}
    )
    assert merged["failure_kind"] == diagnosis.SOURCE_BLOCKED
    assert merged["final_page_kind"] == "platform_page"
    assert merged["final_url"] == "https://www.example.com/blocked"


def test_details_merge_accepts_an_error_without_diagnostics():
    """Anything that is not a browser error adds nothing and breaks nothing."""

    assert reader._browser_failure_details(None) == {}
    assert reader._browser_failure_details(TimeoutError("gone")) == {}
    assert reader._browser_failure_details(None, {"needs_user_action": {"kind": "x"}}) == {
        "needs_user_action": {"kind": "x"}
    }


def test_sign_in_redirect_is_a_login_wall_not_a_network_error(monkeypatch):
    """A measured sign-in landing page outranks the transport code.

    The static fetch failed on transport and the browser then landed on the
    site's own `/login`. Reporting the transport error told the reader to check
    its network for a page that only ever needed a session.
    """

    request = _request("https://www.example.com/post/1")
    landing = "https://www.example.com/login?redirect=%2Fpost%2F1&token=secret"
    error = browser.BrowserChallengeRequired(
        "The site redirected this link to its own sign-in page",
        final_url="https://www.example.com/login",
        page_kind="login_page",
        failure_kind="login_required",
    )
    monkeypatch.setattr(reader, "_is_public_http_url", lambda *a, **k: True)
    monkeypatch.setattr(reader, "_should_read_media_first", lambda *a, **k: False)
    monkeypatch.setattr(reader, "_url_is_video_page", lambda *a, **k: False)
    monkeypatch.setattr(reader, "fetch_feed", lambda *a, **k: None)
    monkeypatch.setattr(reader, "public_api_fallback", lambda *a, **k: None)
    monkeypatch.setattr(reader, "_read_with_isolated_browser", lambda *a, **k: (None, error))
    monkeypatch.setattr(reader, "_fetch_html", _sign_in_wall_fetch)

    response = reader._read_public_page_once(request)

    assert response.result.value == "blocked"
    failure = response.errors[0]
    assert failure.code.value == "challenge_required"
    assert failure.action_required is True
    assert failure.details["failure_kind"] == diagnosis.LOGIN_REQUIRED
    assert failure.details["final_page_kind"] == "login_page"
    assert "token=secret" not in failure.details["final_url"]
    assert [need.type for need in response.needs] == ["authenticate"]


def test_edge_refusal_stays_source_blocked_with_the_landing_page(monkeypatch):
    """A risk-control page is reported as one, and the landing page travels with it."""

    request = _request("https://www.example.com/post/2")
    error = browser.BrowserReadError(
        "The site refused every route Envoy tried with its network risk control",
        final_url="https://www.example.com/verify",
        page_kind="unknown",
        failure_kind="source_blocked",
    )
    monkeypatch.setattr(reader, "_is_public_http_url", lambda *a, **k: True)
    monkeypatch.setattr(reader, "_should_read_media_first", lambda *a, **k: False)
    monkeypatch.setattr(reader, "_url_is_video_page", lambda *a, **k: False)
    monkeypatch.setattr(reader, "fetch_feed", lambda *a, **k: None)
    monkeypatch.setattr(reader, "public_api_fallback", lambda *a, **k: None)
    monkeypatch.setattr(reader, "_read_with_isolated_browser", lambda *a, **k: (None, error))
    monkeypatch.setattr(reader, "_fetch_html", _sign_in_wall_fetch)

    response = reader._read_public_page_once(request)

    failure = response.errors[0]
    assert failure.details["failure_kind"] == diagnosis.SOURCE_BLOCKED
    assert failure.details["final_page_kind"] == "unknown"
    # A session cannot clear an edge refusal, so no sign-in step is offered.
    assert response.needs == []


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.xiaohongshu.com/login", True),
        ("https://www.xiaohongshu.com/login?redirect=%2Fexplore%2F1", True),
        ("https://login.example.com/", True),
        ("https://passport.example.com/web/home", True),
        ("https://www.example.com/sign_in/step2", True),
        ("https://www.example.com/explore/0123456789abcdef", False),
        # A page that merely mentions logging in is not the sign-in route.
        ("https://www.example.com/blog/how-to-login", False),
    ],
)
def test_login_route_detection_reads_the_url_only(url, expected):
    assert browser._looks_like_login_route(url) is expected


def test_page_category_names_the_sign_in_route():
    assert browser._page_category("https://www.example.com/login") == "login_page"
    assert browser._page_category("https://www.xiaohongshu.com/explore/0123") == (
        "xiaohongshu_note"
    )
