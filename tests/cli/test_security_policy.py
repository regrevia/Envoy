"""The public security page must have a private, actionable report path."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def test_security_policy_covers_credentials_and_release_integrity():
    policy = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    assert "https://github.com/regrevia/Envoy/security/advisories/new" in policy
    assert "0.1.68" in policy
    assert "cookie" in policy.lower()
    assert "SHA256SUMS" in policy
    assert "symlink" in policy
    assert "attempt" in policy
    assert "same-user" in policy
