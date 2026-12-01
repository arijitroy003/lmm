"""Tests for multi-user authentication and per-user data isolation."""

from pathlib import Path

import pytest

from db.auth import (
    add_user,
    get_user_data_dir,
    load_users,
    remove_user,
    sync_users_from_env,
    validate_username,
    verify_user,
)


def test_add_verify_and_remove_user(tmp_path: Path) -> None:
    users_file = tmp_path / "users.json"
    add_user("debanjana", "SecretPass123!", users_file=users_file)
    add_user("admin", "AdminPass456!", users_file=users_file)

    assert verify_user("debanjana", "SecretPass123!", users_file=users_file)
    assert verify_user("admin", "AdminPass456!", users_file=users_file)
    assert not verify_user("debanjana", "AdminPass456!", users_file=users_file)
    assert not verify_user("unknown", "SecretPass123!", users_file=users_file)

    # Salted hashes must not store plaintext passwords
    raw = users_file.read_text(encoding="utf-8")
    assert "SecretPass123!" not in raw
    assert "AdminPass456!" not in raw

    assert remove_user("admin", users_file=users_file)
    assert not remove_user("admin", users_file=users_file)
    assert list(load_users(users_file).keys()) == ["debanjana"]


@pytest.mark.parametrize("bad_name", ["", "../etc", "a/b", "user name", "a" * 65])
def test_validate_username_rejects_unsafe_names(bad_name: str) -> None:
    with pytest.raises(ValueError):
        validate_username(bad_name)


def test_get_user_data_dir_isolates_users(tmp_path: Path) -> None:
    dir_a = get_user_data_dir("debanjana", base_dir=tmp_path)
    dir_b = get_user_data_dir("researcher", base_dir=tmp_path)
    assert dir_a != dir_b
    assert dir_a == tmp_path / "users" / "debanjana"
    assert dir_b == tmp_path / "users" / "researcher"


def test_sync_users_from_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    users_file = tmp_path / "users.json"
    monkeypatch.setenv("USER_RESEARCHER_PASSWORD", "EnvPass789!")
    sync_users_from_env(users_file=users_file)
    assert verify_user("researcher", "EnvPass789!", users_file=users_file)


def test_streamlit_login_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("DATA_STORE", str(tmp_path))
    monkeypatch.setenv("LMM_DISABLE_WORKER", "1")
    monkeypatch.setenv("LMM_REQUIRE_AUTH", "1")
    add_user("debanjana", "GatePass123!", users_file=tmp_path / "users.json")

    app = AppTest.from_file(str(Path("app.py").resolve())).run(timeout=30)
    assert any("Sign In" in t.value for t in app.title)
    assert not any("Mixed-model workbench" in t.value for t in app.title)
