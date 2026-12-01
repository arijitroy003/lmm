"""
Multi-user authentication, governance, and audit store for the LMM/GLMM Data Pipeline.

Stores salted PBKDF2-HMAC-SHA256 password hashes and per-user governance metadata
in <DATA_STORE>/users.json, global governance settings in <DATA_STORE>/governance.json,
and an append-only security/governance log in <DATA_STORE>/audit.jsonl.
"""

import argparse
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

USERNAME_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
PBKDF2_ITERATIONS = 200_000
VALID_ROLES = ("researcher", "admin")
LOCKOUT_THRESHOLD = 5
LOCKOUT_SECONDS = 300


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _parse_iso(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    try:
        return datetime.strptime(ts, "%Y-%m-%d %H:%M:%S UTC").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def default_users_file(base_dir: Optional[Path] = None) -> Path:
    """Return the users.json path under DATA_STORE (or given base_dir)."""
    root = base_dir or Path(os.environ.get("DATA_STORE", "data_store"))
    return root / "users.json"


def default_governance_file(base_dir: Optional[Path] = None) -> Path:
    """Return the governance.json path under DATA_STORE (or given base_dir)."""
    root = base_dir or Path(os.environ.get("DATA_STORE", "data_store"))
    return root / "governance.json"


def default_audit_file(base_dir: Optional[Path] = None) -> Path:
    """Return the audit.jsonl path under DATA_STORE (or given base_dir)."""
    root = base_dir or Path(os.environ.get("DATA_STORE", "data_store"))
    return root / "audit.jsonl"


def validate_username(username: str) -> str:
    """Validate that a username is safe for filesystem-isolated storage."""
    if not USERNAME_PATTERN.fullmatch(username):
        raise ValueError(
            "Username must be 1-64 characters using only letters, digits, '_' or '-'."
        )
    return username


def get_user_data_dir(username: str, base_dir: Optional[Path] = None) -> Path:
    """Return the isolated data directory for a validated username."""
    safe_user = validate_username(username)
    root = base_dir or Path(os.environ.get("DATA_STORE", "data_store"))
    return root / "users" / safe_user


def _hash_password(password: str, salt_hex: str) -> str:
    """Derive a PBKDF2-HMAC-SHA256 hex digest for a password and hex salt."""
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        bytes.fromhex(salt_hex),
        PBKDF2_ITERATIONS,
    )
    return digest.hex()


def _normalize_record(username: str, record: dict[str, Any]) -> dict[str, Any]:
    """Ensure backwards-compatible defaults for user governance fields."""
    default_role = "admin" if username == "admin" else "researcher"
    return {
        "salt": record.get("salt", ""),
        "password_hash": record.get("password_hash", ""),
        "role": record.get("role", default_role),
        "disabled": bool(record.get("disabled", False)),
        "quota_mb": int(record.get("quota_mb", 500)),
        "retention_days": int(record.get("retention_days", 0 if default_role == "admin" else 90)),
        "last_login_at": record.get("last_login_at"),
        "failed_attempts": int(record.get("failed_attempts", 0)),
        "locked_until": record.get("locked_until"),
    }


def load_users(users_file: Optional[Path] = None) -> dict[str, dict[str, Any]]:
    """Load user records from disk, returning normalized records."""
    path = users_file or default_users_file()
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {name: _normalize_record(name, rec) for name, rec in raw.items()}


def save_users(
    users: dict[str, dict[str, Any]],
    users_file: Optional[Path] = None,
) -> None:
    """Persist user records atomically to disk with restrictive permissions."""
    path = users_file or default_users_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(users, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp_path, 0o600)
    tmp_path.replace(path)


def add_user(
    username: str,
    password: str,
    users_file: Optional[Path] = None,
    role: Optional[str] = None,
    quota_mb: Optional[int] = None,
    retention_days: Optional[int] = None,
) -> None:
    """Create or update a user with a newly generated salt and PBKDF2 hash."""
    validate_username(username)
    if not password:
        raise ValueError("Password cannot be empty.")
    users = load_users(users_file)
    existing = users.get(username, {})
    chosen_role = role or existing.get("role") or ("admin" if username == "admin" else "researcher")
    if chosen_role not in VALID_ROLES:
        raise ValueError(f"Role must be one of {VALID_ROLES}.")

    gov = load_governance(default_governance_file(users_file.parent if users_file else None))
    default_quota = int(gov.get("default_quota_mb", 500))
    default_retention = 0 if chosen_role == "admin" else int(gov.get("default_retention_days", 90))

    salt_hex = secrets.token_hex(16)
    users[username] = _normalize_record(
        username,
        {
            **existing,
            "salt": salt_hex,
            "password_hash": _hash_password(password, salt_hex),
            "role": chosen_role,
            "quota_mb": default_quota if quota_mb is None else int(quota_mb),
            "retention_days": default_retention if retention_days is None else int(retention_days),
            "failed_attempts": 0,
            "locked_until": None,
        },
    )
    save_users(users, users_file)


def remove_user(username: str, users_file: Optional[Path] = None) -> bool:
    """Remove a user from the auth store. Returns True if removed."""
    users = load_users(users_file)
    if username not in users:
        return False
    del users[username]
    save_users(users, users_file)
    return True


def update_user_governance(
    username: str,
    *,
    role: Optional[str] = None,
    quota_mb: Optional[int] = None,
    retention_days: Optional[int] = None,
    disabled: Optional[bool] = None,
    users_file: Optional[Path] = None,
) -> None:
    """Update governance attributes for an existing user."""
    users = load_users(users_file)
    if username not in users:
        raise KeyError(f"Unknown user: {username}")
    rec = users[username]
    if role is not None:
        if role not in VALID_ROLES:
            raise ValueError(f"Role must be one of {VALID_ROLES}.")
        rec["role"] = role
    if quota_mb is not None:
        rec["quota_mb"] = max(0, int(quota_mb))
    if retention_days is not None:
        rec["retention_days"] = max(0, int(retention_days))
    if disabled is not None:
        rec["disabled"] = bool(disabled)
    save_users(users, users_file)


def unlock_user(username: str, users_file: Optional[Path] = None) -> None:
    """Clear failed login attempts and lockout timer for a user."""
    users = load_users(users_file)
    if username not in users:
        raise KeyError(f"Unknown user: {username}")
    users[username]["failed_attempts"] = 0
    users[username]["locked_until"] = None
    save_users(users, users_file)


def get_user_role(username: str, users_file: Optional[Path] = None) -> str:
    """Return the role for a user ('admin' or 'researcher')."""
    users = load_users(users_file)
    rec = users.get(username)
    if not rec:
        return "researcher"
    return rec.get("role", "researcher")


def verify_user_detailed(
    username: str,
    password: str,
    users_file: Optional[Path] = None,
) -> tuple[bool, str]:
    """Verify credentials with lockout and disabled checks. Returns (ok, reason)."""
    if not username or not password:
        return False, "invalid"
    users = load_users(users_file)
    record = users.get(username)
    if not record:
        return False, "invalid"
    if record.get("disabled"):
        return False, "disabled"

    now = datetime.now(timezone.utc)
    locked_until = _parse_iso(record.get("locked_until"))
    if locked_until and locked_until > now:
        return False, "locked"

    expected_hash = record.get("password_hash", "")
    salt_hex = record.get("salt", "")
    if not expected_hash or not salt_hex:
        return False, "invalid"

    actual_hash = _hash_password(password, salt_hex)
    if hmac.compare_digest(actual_hash, expected_hash):
        record["failed_attempts"] = 0
        record["locked_until"] = None
        record["last_login_at"] = _utc_now_iso()
        save_users(users, users_file)
        return True, "ok"

    attempts = int(record.get("failed_attempts", 0)) + 1
    record["failed_attempts"] = attempts
    if attempts >= LOCKOUT_THRESHOLD:
        until = now + timedelta(seconds=LOCKOUT_SECONDS)
        record["locked_until"] = until.strftime("%Y-%m-%d %H:%M:%S UTC")
        save_users(users, users_file)
        return False, "locked"

    save_users(users, users_file)
    return False, "invalid"


def verify_user(
    username: str,
    password: str,
    users_file: Optional[Path] = None,
) -> bool:
    """Verify username and password using constant-time comparison."""
    ok, _ = verify_user_detailed(username, password, users_file=users_file)
    return ok


def sync_users_from_env(users_file: Optional[Path] = None) -> None:
    """Sync users from APP_USERNAME/APP_PASSWORD and USER_<NAME>_PASSWORD env vars."""
    path = users_file or default_users_file()
    existing = load_users(path)
    env_user = os.environ.get("APP_USERNAME", "").strip()
    env_pass = os.environ.get("APP_PASSWORD", "")
    if not path.exists() and env_user and env_pass:
        add_user(env_user, env_pass, users_file=path)
        existing = load_users(path)

    for key, password in os.environ.items():
        if key.startswith("USER_") and key.endswith("_PASSWORD") and password:
            username = key[len("USER_"):-len("_PASSWORD")].lower()
            if USERNAME_PATTERN.fullmatch(username) and username not in existing:
                add_user(username, password, users_file=path)


def get_user_disk_usage_mb(username: str, base_dir: Optional[Path] = None) -> float:
    """Compute total disk usage in MB for a user's isolated data directory."""
    user_dir = get_user_data_dir(username, base_dir=base_dir)
    if not user_dir.exists():
        return 0.0
    total_bytes = sum(p.stat().st_size for p in user_dir.rglob("*") if p.is_file())
    return round(total_bytes / (1024 * 1024), 2)


def is_over_quota(
    username: str,
    base_dir: Optional[Path] = None,
    users_file: Optional[Path] = None,
) -> tuple[bool, float, int]:
    """Return (over_quota, used_mb, quota_mb). A quota of 0 means unlimited."""
    uf = users_file or default_users_file(base_dir)
    users = load_users(uf)
    rec = users.get(username)
    if not rec:
        return False, 0.0, 0
    quota_mb = int(rec.get("quota_mb", 500))
    used_mb = get_user_disk_usage_mb(username, base_dir=base_dir)
    if quota_mb <= 0:
        return False, used_mb, 0
    return used_mb >= quota_mb, used_mb, quota_mb


def purge_user_data(username: str, base_dir: Optional[Path] = None) -> int:
    """Delete a user's isolated data directory and return bytes freed."""
    user_dir = get_user_data_dir(username, base_dir=base_dir)
    if not user_dir.exists():
        return 0
    freed = sum(p.stat().st_size for p in user_dir.rglob("*") if p.is_file())
    shutil.rmtree(user_dir)
    return freed


def load_governance(gov_file: Optional[Path] = None) -> dict[str, Any]:
    """Load global governance settings."""
    path = gov_file or default_governance_file()
    defaults: dict[str, Any] = {
        "maintenance_mode": False,
        "maintenance_message": "Scheduled maintenance in progress. Please try again shortly.",
        "default_quota_mb": 500,
        "default_retention_days": 90,
    }
    if not path.exists():
        return defaults
    stored = json.loads(path.read_text(encoding="utf-8"))
    return {**defaults, **stored}


def save_governance(gov: dict[str, Any], gov_file: Optional[Path] = None) -> None:
    """Persist global governance settings atomically."""
    path = gov_file or default_governance_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(gov, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(path)


def record_audit_event(
    event: str,
    actor: str,
    target: str = "",
    detail: str = "",
    audit_file: Optional[Path] = None,
) -> None:
    """Append a structured governance/security event to audit.jsonl."""
    path = audit_file or default_audit_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "timestamp": _utc_now_iso(),
        "event": event,
        "actor": actor,
        "target": target,
        "detail": detail,
    }
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\n")


def load_audit_events(
    limit: int = 150,
    audit_file: Optional[Path] = None,
) -> list[dict[str, str]]:
    """Read the most recent audit events (newest first)."""
    path = audit_file or default_audit_file()
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in lines if line.strip()]
    return list(reversed(events[-limit:]))


def _main() -> None:
    parser = argparse.ArgumentParser(description="Manage LMM/GLMM pipeline users.")
    sub = parser.add_subparsers(dest="command", required=True)

    add_p = sub.add_parser("add", help="Add or update a user")
    add_p.add_argument("username", help="Username (letters, digits, _, -)")
    add_p.add_argument("--password", help="Password (prompts if omitted)")
    add_p.add_argument("--role", choices=VALID_ROLES, help="User role")

    sub.add_parser("list", help="List configured usernames")

    rm_p = sub.add_parser("remove", help="Remove a user")
    rm_p.add_argument("username", help="Username to remove")

    args = parser.parse_args()
    if args.command == "add":
        pwd = args.password or getpass.getpass(f"Password for {args.username}: ")
        add_user(args.username, pwd, role=args.role)
        print(f"User '{args.username}' saved.")
    elif args.command == "list":
        for name, rec in sorted(load_users().items()):
            print(f"{name} ({rec['role']})")
    elif args.command == "remove":
        if remove_user(args.username):
            print(f"User '{args.username}' removed.")
        else:
            print(f"User '{args.username}' not found.")


if __name__ == "__main__":
    _main()
