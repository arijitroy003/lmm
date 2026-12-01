# User management specification

## Purpose and status

Read this for login, account administration, session access, and workspace boundaries.
This owns access and governance behavior; [deployment](deployment-spec.md) owns
environment setup and [persistence](persistence-provenance-spec.md) owns analysis storage.
Implemented behavior was inspected at source revision
`171896afac3227f5c80b0f23c62c8cf8b787a9a1`. This is a code contract, not a live security audit.

## Inputs, outputs, and defaults

- The base store is `DATA_STORE`, default `data_store`. `users.json` contains
  account records; `governance.json` contains global settings; `audit.jsonl` records events.
- Usernames match `^[a-zA-Z0-9_-]{1,64}$`. Roles are `researcher` and `admin`.
  The username `admin` receives the admin default; an explicit role takes precedence.
- Passwords use salted PBKDF2-HMAC-SHA256, 200,000 iterations and a random
  16-byte salt. Verification uses constant-time digest comparison.
- Default quota is 500 MiB. Default retention metadata is 90 days for researchers,
  zero for admins. Zero quota means unlimited; retention does not schedule deletion.
- User stores live at `users/<username>/` beneath the base store. Each has its
  own DuckDB database, uploads, runs, and figures.

## Implemented behavior and invariants

- With configured users, the app requires login. Without users, local shared
  mode is permitted unless `LMM_REQUIRE_AUTH=1`; that setting fails closed when
  no accounts exist. It does not create an account automatically.
- `APP_USERNAME`/`APP_PASSWORD` seed an absent users file. `USER_<NAME>_PASSWORD`
  seeds missing accounts with lowercase names; existing passwords are not overwritten.
- Existing sessions are checked against current account existence, disabled status,
  and maintenance settings on app reruns. Removed/disabled accounts lose access.
  Maintenance blocks researchers while admins retain access.
- Five failed password attempts lock an account for 300 seconds. Successful login
  clears failure state and records last login. Admin unlock clears counters and expiry.
- The app selects the authenticated user's store before opening analyses. A run ID
  does not select another user's store. Admin Portal access requires the admin role.
- Admin controls include account creation/password changes, roles, disabling,
  unlocking, quotas, retention metadata, maintenance, usage, audit view, and purge.
  Removing an account removes its credential record; it does not remove its workspace.
  Purging a workspace deletes that user's directory without a trash/undo layer.
- Quotas are checked before UI analysis creation, including revisions. Usage scans
  workspace files; reaching the limit blocks creation. Existing evidence remains readable.
- User configuration is saved via temporary file and atomic replacement with mode
  `0600`. Audit records contain timestamp, event, actor, target, and detail; the UI
  presents recent records. CLI administration uses `python -m db.auth` from the checkout.

## Errors, compatibility, and gaps

- Invalid credentials, disabled/locked accounts, missing required setup, and quota
  exhaustion are surfaced by the UI. Never work around tenant checks to repair a run.
- Authentication is application-managed: no SSO/OIDC, MFA, email reset, or explicit
  session-expiry timer is implemented. Session state is not a general API token service.
- **Retention is metadata only. Automatic age-based cleanup is not implemented.**
  Quotas are not filesystem hard limits and are not enforced on every artifact write
  or the one-shot CLI. An in-flight analysis can increase usage past the limit.
- Auth helper functions do not themselves enforce admin roles; their caller must.
  There is no cross-process auth-file locking or tamper-evident audit ledger.
- Historical shared stores remain separate from authenticated user directories;
  account creation does not automatically migrate shared analyses.

## Source and verification

- Sources: [auth helpers](../db/auth.py), [login gate](../app.py),
  [Admin Portal](../pipeline/admin_ui.py).
- Tests: [authentication and RBAC](../tests/test_auth.py), especially
  `test_streamlit_login_gate_and_admin_portal_rbac`, `test_lockout_disable_and_unlock`,
  and `test_quota_and_purge_isolation`.
- Verify with disposable accounts/stores: researcher cannot enter Admin Portal;
  disabling invalidates a session; quotas block new work without hiding saved results;
  purge affects only its target. Do not use real user workspaces for destructive tests.
