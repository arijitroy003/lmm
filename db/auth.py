"""
Multi-user authentication store for the LMM/GLMM Data Pipeline.

Stores salted PBKDF2-HMAC-SHA256 password hashes in data_store/users.json
and provides a CLI (`python -m db.auth add|list|remove`) for admin management.
"""

import argparse
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
from pathlib import Path
from typing import Optional

USERS_FILE = Path(__file__).parent.parent / "data_store" / "users.json"
USERNAME_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
PBKDF2_ITERATIONS = 200_000


def validate_username(username: str) -> str:
    """Validate that a username is safe for filesystem-isolated storage."""
    if not USERNAME_PATTERN.fullmatch(username):
        raise ValueError(
            "Username must be 1-64 characters using only letters, digits, '_' or '-'."
        )
    return username


def _hash_password(password: str, salt_hex: str) -> str:
    """Derive a PBKDF2-HMAC-SHA256 hex digest for a password and hex salt."""
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        bytes.fromhex(salt_hex),
        PBKDF2_ITERATIONS,
    )
    return digest.hex()


def load_users(users_file: Path = USERS_FILE) -> dict[str, dict[str, str]]:
    """Load user records from disk, returning an empty dict if missing."""
    if not users_file.exists():
        return {}
    return json.loads(users_file.read_text(encoding="utf-8"))


def save_users(users: dict[str, dict[str, str]], users_file: Path = USERS_FILE) -> None:
    """Persist user records atomically to disk with restrictive permissions."""
    users_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = users_file.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(users, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp_path, 0o600)
    tmp_path.replace(users_file)


def add_user(
    username: str,
    password: str,
    users_file: Path = USERS_FILE,
) -> None:
    """Create or update a user with a newly generated salt and PBKDF2 hash."""
    validate_username(username)
    if not password:
        raise ValueError("Password cannot be empty.")
    users = load_users(users_file)
    salt_hex = secrets.token_hex(16)
    users[username] = {
        "salt": salt_hex,
        "password_hash": _hash_password(password, salt_hex),
    }
    save_users(users, users_file)


def remove_user(username: str, users_file: Path = USERS_FILE) -> bool:
    """Remove a user from the auth store. Returns True if removed."""
    users = load_users(users_file)
    if username not in users:
        return False
    del users[username]
    save_users(users, users_file)
    return True


def verify_user(
    username: str,
    password: str,
    users_file: Path = USERS_FILE,
) -> bool:
    """Verify username and password using constant-time comparison."""
    if not username or not password:
        return False
    users = load_users(users_file)
    record: Optional[dict[str, str]] = users.get(username)
    if not record:
        return False
    expected_hash = record.get("password_hash", "")
    salt_hex = record.get("salt", "")
    if not expected_hash or not salt_hex:
        return False
    actual_hash = _hash_password(password, salt_hex)
    return hmac.compare_digest(actual_hash, expected_hash)


def sync_users_from_env(users_file: Path = USERS_FILE) -> None:
    """Sync users from APP_USERNAME/APP_PASSWORD and USER_<NAME>_PASSWORD env vars."""
    env_user = os.environ.get("APP_USERNAME", "").strip()
    env_pass = os.environ.get("APP_PASSWORD", "")
    if not users_file.exists() and env_user and env_pass:
        add_user(env_user, env_pass, users_file=users_file)

    for key, password in os.environ.items():
        if key.startswith("USER_") and key.endswith("_PASSWORD") and password:
            username = key[len("USER_"):-len("_PASSWORD")].lower()
            if USERNAME_PATTERN.fullmatch(username):
                add_user(username, password, users_file=users_file)


def _main() -> None:
    parser = argparse.ArgumentParser(description="Manage LMM/GLMM pipeline users.")
    sub = parser.add_subparsers(dest="command", required=True)

    add_p = sub.add_parser("add", help="Add or update a user")
    add_p.add_argument("username", help="Username (letters, digits, _, -)")
    add_p.add_argument("--password", help="Password (prompts if omitted)")

    sub.add_parser("list", help="List configured usernames")

    rm_p = sub.add_parser("remove", help="Remove a user")
    rm_p.add_argument("username", help="Username to remove")

    args = parser.parse_args()
    if args.command == "add":
        pwd = args.password or getpass.getpass(f"Password for {args.username}: ")
        add_user(args.username, pwd)
        print(f"User '{args.username}' saved.")
    elif args.command == "list":
        for name in sorted(load_users()):
            print(name)
    elif args.command == "remove":
        if remove_user(args.username):
            print(f"User '{args.username}' removed.")
        else:
            print(f"User '{args.username}' not found.")


if __name__ == "__main__":
    _main()
