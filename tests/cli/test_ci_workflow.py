"""The installer tests must run where their supported shells are available."""

from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def workflow() -> str:
    return (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")


def test_posix_installer_tests_are_not_excluded_from_ci(workflow: str):
    """The health check and default profile changed together, so their tests
    cannot be left to a local-only suite while CI reports a false green."""
    backend = workflow[workflow.index("  backend:") : workflow.index("  lint:")]
    assert "tests/test_install_script.py" in backend
    assert "run: bash scripts/check_installer_offline.sh" in backend


def test_macos_runs_the_native_posix_installer_tests(workflow: str):
    macos = workflow[workflow.index("  standalone-macos:") : workflow.index("  dsh-plugin:")]
    assert "tests/test_install_script.py" in macos
