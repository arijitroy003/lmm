"""Admin portal UI for user management and user data governance."""

import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import polars as pl
import streamlit as st

from db.auth import (
    VALID_ROLES,
    add_user,
    default_audit_file,
    default_governance_file,
    default_users_file,
    get_user_data_dir,
    get_user_disk_usage_mb,
    load_audit_events,
    load_governance,
    load_users,
    purge_user_data,
    record_audit_event,
    remove_user,
    save_governance,
    unlock_user,
    update_user_governance,
)
from pipeline.workflow import Workflow


def _user_status_label(rec: dict[str, Any]) -> str:
    if rec.get("disabled"):
        return "Disabled"
    locked_until = rec.get("locked_until")
    if locked_until:
        try:
            dt = datetime.strptime(locked_until, "%Y-%m-%d %H:%M:%S UTC").replace(tzinfo=timezone.utc)
            if dt > datetime.now(timezone.utc):
                return f"Locked until {locked_until}"
        except ValueError:
            pass
    return "Active"


def _count_user_runs(user_dir: Path) -> int:
    if not (user_dir / "data.duckdb").exists():
        return 0
    try:
        return Workflow(str(user_dir)).list_runs().height
    except Exception:
        return 0


def render_admin_portal(
    base_dir: Path,
    active_user: str,
    runtime_info: dict[str, Any],
    worker_error: Optional[str] = None,
) -> None:
    """Render the User Management & User Data Governance portal."""
    users_file = default_users_file(base_dir)
    gov_file = default_governance_file(base_dir)
    audit_file = default_audit_file(base_dir)

    users = load_users(users_file)
    gov = load_governance(gov_file)

    rows = []
    total_disk_mb = 0.0
    total_runs = 0
    active_count = 0
    for uname in sorted(users):
        rec = users[uname]
        status = _user_status_label(rec)
        if status == "Active":
            active_count += 1
        user_dir = get_user_data_dir(uname, base_dir)
        used_mb = get_user_disk_usage_mb(uname, base_dir)
        runs = _count_user_runs(user_dir)
        quota_mb = int(rec.get("quota_mb", 500))
        pct = round((used_mb / quota_mb) * 100, 1) if quota_mb > 0 else 0.0
        total_disk_mb += used_mb
        total_runs += runs
        rows.append(
            {
                "Username": uname,
                "Role": rec.get("role", "researcher"),
                "Status": status,
                "Runs": runs,
                "Used (MB)": used_mb,
                "Quota (MB)": quota_mb if quota_mb > 0 else "Unlimited",
                "Usage (%)": f"{pct}%" if quota_mb > 0 else "—",
                "Retention (Days)": rec.get("retention_days", 90) or "Unlimited",
                "Last Login": rec.get("last_login_at") or "Never",
            }
        )

    st.subheader("User Management & Data Governance")
    st.caption("Operational metadata only — raw user datasets and analysis results remain isolated.")

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Users", len(users), f"{active_count} active")
    c2.metric("Workspace Disk", f"{total_disk_mb:.1f} MB")
    c3.metric("Total Runs", total_runs)
    c4.metric("Maintenance Mode", "On" if gov["maintenance_mode"] else "Off")

    tab_overview, tab_lifecycle, tab_gov, tab_audit = st.tabs(
        ["Users & Quotas", "User Lifecycle", "Data Governance & Purge", "Audit Log"]
    )

    with tab_overview:
        if rows:
            st.dataframe(pl.DataFrame(rows), width="stretch", hide_index=True)
        else:
            st.info("No users configured.")
        disk = shutil.disk_usage(base_dir)
        free_gb = disk.free / (1024**3)
        r_status = runtime_info.get("R", "ready") if runtime_info.get("available") else runtime_info.get("error", "unavailable")
        st.caption(f"R engine: {r_status} · Host disk free: {free_gb:.1f} GB")
        if worker_error:
            st.warning(f"Worker warning: {worker_error}")

    with tab_lifecycle:
        col_create, col_edit = st.columns(2)

        with col_create:
            st.markdown("#### Create User")
            with st.form("admin_create_user", clear_on_submit=True):
                new_user = st.text_input("Username")
                new_pass = st.text_input("Password", type="password")
                new_role = st.selectbox("Role", options=list(VALID_ROLES))
                new_quota = st.number_input("Storage Quota (MB, 0 = unlimited)", min_value=0, value=int(gov["default_quota_mb"]), step=50)
                new_ret = st.number_input("Retention (Days, 0 = unlimited)", min_value=0, value=int(gov["default_retention_days"]), step=30)
                if st.form_submit_button("Create User", type="primary"):
                    try:
                        clean = new_user.strip()
                        if clean in users:
                            st.error(f"User '{clean}' already exists.")
                        else:
                            add_user(
                                clean,
                                new_pass,
                                users_file=users_file,
                                role=new_role,
                                quota_mb=int(new_quota),
                                retention_days=int(new_ret),
                            )
                            record_audit_event("user_created", active_user, target=clean, detail=f"role={new_role},quota={new_quota}MB", audit_file=audit_file)
                            st.success(f"Created user '{clean}'.")
                            st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))

        with col_edit:
            st.markdown("#### Edit User Policy & Status")
            usernames = sorted(users.keys())
            target = st.selectbox("Select User", options=usernames, key="gov_target_user")
            rec = users[target]

            with st.form("admin_edit_policy"):
                edit_role = st.selectbox("Role", options=list(VALID_ROLES), index=list(VALID_ROLES).index(rec.get("role", "researcher")))
                edit_quota = st.number_input("Storage Quota (MB, 0 = unlimited)", min_value=0, value=int(rec.get("quota_mb", 500)), step=50)
                edit_ret = st.number_input("Retention (Days, 0 = unlimited)", min_value=0, value=int(rec.get("retention_days", 90)), step=30)
                if st.form_submit_button("Save Policy"):
                    if target == active_user and edit_role != "admin":
                        st.error("You cannot remove your own admin role.")
                    else:
                        update_user_governance(
                            target,
                            role=edit_role,
                            quota_mb=int(edit_quota),
                            retention_days=int(edit_ret),
                            users_file=users_file,
                        )
                        record_audit_event("governance_updated", active_user, target=target, detail=f"role={edit_role},quota={edit_quota}MB,ret={edit_ret}d", audit_file=audit_file)
                        st.success(f"Updated policy for '{target}'.")
                        st.rerun()

            b1, b2, b3 = st.columns(3)
            with b1:
                is_disabled = bool(rec.get("disabled"))
                btn_label = "Enable" if is_disabled else "Disable"
                if st.button(btn_label, key="toggle_disable", width="stretch"):
                    if target == active_user and not is_disabled:
                        st.error("Cannot disable your own active account.")
                    else:
                        update_user_governance(target, disabled=not is_disabled, users_file=users_file)
                        record_audit_event("user_enabled" if is_disabled else "user_disabled", active_user, target=target, audit_file=audit_file)
                        st.rerun()
            with b2:
                if st.button("Unlock", key="unlock_btn", width="stretch"):
                    unlock_user(target, users_file=users_file)
                    record_audit_event("user_unlocked", active_user, target=target, audit_file=audit_file)
                    st.rerun()
            with b3:
                if st.button("Delete", key="delete_btn", width="stretch"):
                    if target == active_user:
                        st.error("Cannot delete your own active account.")
                    else:
                        remove_user(target, users_file=users_file)
                        record_audit_event("user_deleted", active_user, target=target, audit_file=audit_file)
                        st.rerun()

            with st.form("admin_reset_pw", clear_on_submit=True):
                reset_pw = st.text_input("New Password", type="password")
                if st.form_submit_button("Reset Password"):
                    try:
                        add_user(target, reset_pw, users_file=users_file)
                        record_audit_event("password_reset", active_user, target=target, audit_file=audit_file)
                        st.success(f"Password updated for '{target}'.")
                    except ValueError as exc:
                        st.error(str(exc))

    with tab_gov:
        col_global, col_purge = st.columns(2)

        with col_global:
            st.markdown("#### Global Defaults & Maintenance Mode")
            with st.form("gov_global_form"):
                maint = st.checkbox("Enable Maintenance Mode (blocks non-admin logins)", value=bool(gov["maintenance_mode"]))
                maint_msg = st.text_input("Maintenance Banner", value=str(gov["maintenance_message"]))
                def_quota = st.number_input("Default Quota for New Users (MB)", min_value=0, value=int(gov["default_quota_mb"]), step=50)
                def_ret = st.number_input("Default Retention for New Users (Days)", min_value=0, value=int(gov["default_retention_days"]), step=30)
                if st.form_submit_button("Save Global Settings", type="primary"):
                    save_governance(
                        {
                            "maintenance_mode": maint,
                            "maintenance_message": maint_msg,
                            "default_quota_mb": int(def_quota),
                            "default_retention_days": int(def_ret),
                        },
                        gov_file=gov_file,
                    )
                    record_audit_event("maintenance_updated", active_user, detail=f"maintenance={maint},def_quota={def_quota}MB", audit_file=audit_file)
                    st.success("Global governance settings saved.")
                    st.rerun()

        with col_purge:
            st.markdown("#### Purge User Workspace Data")
            st.warning("Permanently deletes all uploaded files, DuckDB tables, and exports for the selected user.")
            purge_target = st.selectbox("Target User", options=sorted(users.keys()), key="purge_target")
            confirm_text = st.text_input("Type the username to confirm purge", key="purge_confirm")
            if st.button("Purge Workspace Data", type="secondary"):
                if confirm_text != purge_target:
                    st.error("Confirmation username does not match.")
                else:
                    freed = purge_user_data(purge_target, base_dir=base_dir)
                    freed_mb = round(freed / (1024 * 1024), 2)
                    record_audit_event("user_data_purged", active_user, target=purge_target, detail=f"freed={freed_mb}MB", audit_file=audit_file)
                    st.success(f"Purged '{purge_target}' workspace ({freed_mb} MB freed).")
                    st.rerun()

    with tab_audit:
        events = load_audit_events(limit=150, audit_file=audit_file)
        if not events:
            st.info("No audit events recorded yet.")
        else:
            event_types = ["All"] + sorted({e["event"] for e in events})
            selected_type = st.selectbox("Filter by event", options=event_types)
            filtered = events if selected_type == "All" else [e for e in events if e["event"] == selected_type]
            st.dataframe(pl.DataFrame(filtered), width="stretch", hide_index=True)
