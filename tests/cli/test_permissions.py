"""Owner-only permissions are real on both POSIX and Windows."""

from __future__ import annotations

import subprocess

import pytest

from envoy_cli import permissions


def test_a_persisted_file_is_owner_only(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{}", encoding="utf-8")
    permissions.restrict_to_owner(path)
    assert permissions.is_owner_only(path)


def test_a_directory_is_owner_only(tmp_path):
    path = tmp_path / "state"
    path.mkdir()
    permissions.restrict_to_owner(path, directory=True)
    assert permissions.is_owner_only(path)


def test_windows_uses_an_acl_instead_of_posix_mode_bits(monkeypatch, tmp_path):
    """NTFS ignores chmod, so the intent has to be stated with icacls."""

    emitted: list[list[str]] = []

    def _run(command, **kwargs):
        emitted.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(permissions, "_running_on_windows", lambda: True)
    monkeypatch.setattr(permissions, "_owner_sid", lambda: "S-1-5-21-1-2-3-1001")
    monkeypatch.setattr(permissions.subprocess, "run", _run)

    path = tmp_path / "config.json"
    path.write_text("{}", encoding="utf-8")
    permissions.restrict_to_owner(path)

    assert emitted
    command = next(command for command in emitted if command[0] == "powershell")
    assert command[0] == "powershell"
    script = next(value for value in command if "SetAccessRuleProtection" in value)
    assert "RemoveAccessRule" in script
    assert "SetAccessRule" in script
    assert "S-1-5-21-1-2-3-1001" in command


def test_windows_removes_existing_non_owner_grants(monkeypatch, tmp_path):
    sid = "S-1-5-21-1-2-3-1001"
    emitted = []
    monkeypatch.setattr(permissions, "_running_on_windows", lambda: True)
    monkeypatch.setattr(permissions, "_owner_sid", lambda: sid)
    monkeypatch.setattr(permissions, "_owner_name", lambda: "DESKTOP-ABC\\runner")
    path = tmp_path / "config.json"
    path.write_text("{}", encoding="utf-8")

    def run(command, **kwargs):
        emitted.append(command)
        listing = (
            f"{path} DESKTOP-ABC\\runner:(F)\n"
            "                    BUILTIN\\Users:(RX)\n"
        ) if command[:2] == ["icacls", str(path)] and len(command) == 2 else ""
        return subprocess.CompletedProcess(command, 0, stdout=listing, stderr="")

    monkeypatch.setattr(permissions.subprocess, "run", run)
    permissions.restrict_to_owner(path)

    command = next(command for command in emitted if command[0] == "powershell")
    assert command[0] == "powershell"
    script = next(value for value in command if "SetAccessRuleProtection" in value)
    assert "RemoveAccessRule" in script
    assert "SetAccessRule" in script
    assert sid in command


def test_windows_new_file_inherits_a_secured_parent_without_an_acl_process(monkeypatch, tmp_path):
    monkeypatch.setattr(permissions, "_running_on_windows", lambda: True)
    monkeypatch.setattr(
        permissions,
        "is_owner_only",
        lambda path: path == tmp_path,
    )

    def unexpected(*args, **kwargs):
        raise AssertionError("a secured parent must not spawn another ACL process")

    monkeypatch.setattr(permissions, "_system_run", unexpected)
    permissions.restrict_to_owner(tmp_path / "new-session.json.tmp")


def test_windows_acl_reader_accepts_only_the_running_account(monkeypatch, tmp_path):
    import subprocess as sp

    monkeypatch.setattr(permissions, "_running_on_windows", lambda: True)
    monkeypatch.setattr(permissions, "_owner_name", lambda: "DESKTOP-ABC\\runner")
    path = tmp_path / "config.json"
    path.write_text("{}", encoding="utf-8")

    def _owner_only(command, **kwargs):
        return sp.CompletedProcess(
            command,
            0,
            stdout=(
                f"{path} DESKTOP-ABC\\runner:(F)\n"
                "\nSuccessfully processed 1 files; Failed processing 0 files\n"
            ),
            stderr="",
        )

    monkeypatch.setattr(permissions.subprocess, "run", _owner_only)
    assert permissions.is_owner_only(path) is True

    def _everyone(command, **kwargs):
        return sp.CompletedProcess(
            command,
            0,
            stdout=(
                f"{path} DESKTOP-ABC\\runner:(F)\n"
                "                    BUILTIN\\Users:(RX)\n"
                "\nSuccessfully processed 1 files; Failed processing 0 files\n"
            ),
            stderr="",
        )

    monkeypatch.setattr(permissions.subprocess, "run", _everyone)
    assert permissions.is_owner_only(path) is False

    def _system_too(command, **kwargs):
        return sp.CompletedProcess(
            command,
            0,
            stdout=(
                f"{path} DESKTOP-ABC\\runner:(F)\n"
                "                    NT AUTHORITY\\SYSTEM:(F)\n"
                "                    BUILTIN\\Administrators:(F)\n"
                "\nSuccessfully processed 1 files; Failed processing 0 files\n"
            ),
            stderr="",
        )

    monkeypatch.setattr(permissions.subprocess, "run", _system_too)
    assert permissions.is_owner_only(path) is True


def test_windows_acl_accepts_the_running_users_sid(monkeypatch, tmp_path):
    sid = "S-1-5-21-1-2-3-1001"
    monkeypatch.setattr(permissions, "_running_on_windows", lambda: True)
    monkeypatch.setattr(permissions, "_owner_name", lambda: "DESKTOP-ABC\\runner")
    monkeypatch.setattr(permissions, "_owner_sid", lambda: sid)
    path = tmp_path / "config.json"
    path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(
        permissions.subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(
            command, 0, stdout=f"{path} {sid}:(F)\n", stderr="",
        ),
    )
    assert permissions.is_owner_only(path) is True


def test_a_mode_that_leaves_a_file_world_readable_is_reported(monkeypatch, tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{}", encoding="utf-8")
    path.chmod(0o644)
    if pytest.importorskip("os").name == "nt":  # pragma: no cover - POSIX assertion
        pytest.skip("NTFS does not carry POSIX mode bits")
    assert permissions.is_owner_only(path) is False
