"""Tests for multi-user authentication, RBAC, and user data governance."""

from pathlib import Path

import pytest

from db.auth import (
    LOCKOUT_THRESHOLD,
    add_user,
    get_user_data_dir,
    get_user_role,
    is_over_quota,
    load_audit_events,
    load_governance,
    load_users,
    purge_user_data,
    record_audit_event,
    remove_user,
    save_governance,
    sync_users_from_env,
    unlock_user,
    update_user_governance,
    validate_username,
    verify_user,
    verify_user_detailed,
)


def test_add_verify_and_remove_user(tmp_path: Path) -> None:
    users_file = tmp_path / "users.json"
    add_user("debanjana", "SecretPass123!", users_file=users_file)
    add_user("admin", "AdminPass456!", users_file=users_file)

    assert verify_user("debanjana", "SecretPass123!", users_file=users_file)
    assert verify_user("admin", "AdminPass456!", users_file=users_file)
    assert not verify_user("debanjana", "AdminPass456!", users_file=users_file)
    assert not verify_user("unknown", "SecretPass123!", users_file=users_file)

    assert get_user_role("admin", users_file=users_file) == "admin"
    assert get_user_role("debanjana", users_file=users_file) == "researcher"

    raw = users_file.read_text(encoding="utf-8")
    assert "SecretPass123!" not in raw
    assert "AdminPass456!" not in raw

    assert remove_user("admin", users_file=users_file)
    assert not remove_user("admin", users_file=users_file)
    assert list(load_users(users_file).keys()) == ["debanjana"]


def test_lockout_disable_and_unlock(tmp_path: Path) -> None:
    users_file = tmp_path / "users.json"
    add_user("debanjana", "GoodPass1!", users_file=users_file)

    for _ in range(LOCKOUT_THRESHOLD):
        ok, reason = verify_user_detailed("debanjana", "WrongPass", users_file=users_file)
        assert not ok
    assert reason == "locked"

    # Even correct password is blocked while locked
    ok, reason = verify_user_detailed("debanjana", "GoodPass1!", users_file=users_file)
    assert not ok
    assert reason == "locked"

    unlock_user("debanjana", users_file=users_file)
    ok, reason = verify_user_detailed("debanjana", "GoodPass1!", users_file=users_file)
    assert ok and reason == "ok"

    update_user_governance("debanjana", disabled=True, users_file=users_file)
    ok, reason = verify_user_detailed("debanjana", "GoodPass1!", users_file=users_file)
    assert not ok and reason == "disabled"


def test_quota_and_purge_isolation(tmp_path: Path) -> None:
    users_file = tmp_path / "users.json"
    add_user("debanjana", "Pass1!", users_file=users_file, quota_mb=1)
    add_user("researcher", "Pass2!", users_file=users_file, quota_mb=1)

    dir_a = get_user_data_dir("debanjana", base_dir=tmp_path)
    dir_b = get_user_data_dir("researcher", base_dir=tmp_path)
    dir_a.mkdir(parents=True, exist_ok=True)
    dir_b.mkdir(parents=True, exist_ok=True)

    (dir_a / "big.bin").write_bytes(b"x" * (1024 * 1024 + 10))
    (dir_b / "small.bin").write_bytes(b"y" * 100)

    over_a, used_a, quota_a = is_over_quota("debanjana", base_dir=tmp_path, users_file=users_file)
    over_b, _, _ = is_over_quota("researcher", base_dir=tmp_path, users_file=users_file)
    assert over_a and used_a >= 1.0 and quota_a == 1
    assert not over_b

    freed = purge_user_data("debanjana", base_dir=tmp_path)
    assert freed > 1024 * 1024
    assert not dir_a.exists()
    assert (dir_b / "small.bin").exists()


def test_governance_and_audit_log(tmp_path: Path) -> None:
    gov_file = tmp_path / "governance.json"
    audit_file = tmp_path / "audit.jsonl"

    save_governance({"maintenance_mode": True, "maintenance_message": "Maintenance", "default_quota_mb": 250, "default_retention_days": 30}, gov_file=gov_file)
    gov = load_governance(gov_file)
    assert gov["maintenance_mode"] is True
    assert gov["default_quota_mb"] == 250

    record_audit_event("user_data_purged", "admin", target="debanjana", detail="freed=1.0MB", audit_file=audit_file)
    events = load_audit_events(audit_file=audit_file)
    assert len(events) == 1
    assert events[0]["event"] == "user_data_purged"
    assert events[0]["target"] == "debanjana"


@pytest.mark.parametrize("bad_name", ["", "../etc", "a/b", "user name", "a" * 65])
def test_validate_username_rejects_unsafe_names(bad_name: str) -> None:
    with pytest.raises(ValueError):
        validate_username(bad_name)


def test_sync_users_from_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    users_file = tmp_path / "users.json"
    monkeypatch.setenv("USER_RESEARCHER_PASSWORD", "EnvPass789!")
    sync_users_from_env(users_file=users_file)
    assert verify_user("researcher", "EnvPass789!", users_file=users_file)


def test_streamlit_login_gate_and_admin_portal_rbac(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("DATA_STORE", str(tmp_path))
    monkeypatch.setenv("LMM_DISABLE_WORKER", "1")
    monkeypatch.setenv("LMM_REQUIRE_AUTH", "1")
    add_user("admin", "AdminGate123!", users_file=tmp_path / "users.json", role="admin")
    add_user("debanjana", "UserGate123!", users_file=tmp_path / "users.json", role="researcher")

    app = AppTest.from_file(str(Path("app.py").resolve())).run(timeout=30)
    assert any("Sign In" in t.value for t in app.title)

    app.text_input[0].set_value("admin")
    app.text_input[1].set_value("AdminGate123!")
    app.button[0].click().run(timeout=30)
    assert any("User Management & Data Governance" in s.value for s in app.subheader)
