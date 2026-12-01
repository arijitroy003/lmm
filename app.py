import json
import os
from datetime import datetime, timezone
from pathlib import Path
import polars as pl
import streamlit as st
from pipeline.preprocessing import read_dataset, prepare, distribution_summary
from pipeline.workflow import Workflow, assessment, ACTIVE, eligible_families, with_selection
from pipeline.worker import Worker
from pipeline import engine
from pipeline.figures import figure_builder
from pipeline.intake_ui import upload_controls
from pipeline.reporting import P_VALUE_POLICY, report_records, format_p_value
from pipeline.review_ui import PROBLEMS, STYLE, facts_html, summary_html, stage_state
from pipeline.admin_ui import render_admin_portal
from db.auth import (
    default_audit_file,
    default_governance_file,
    default_users_file,
    get_user_data_dir,
    get_user_role,
    is_over_quota,
    load_governance,
    load_users,
    record_audit_event,
    sync_users_from_env,
    verify_user_detailed,
)

st.set_page_config(page_title="Mixed-model workbench", page_icon="🔬", layout="wide")
BASE_DIRECTORY = Path(os.environ.get("DATA_STORE", "data_store")).resolve()


def _require_login(base_dir: Path) -> str | None:
    """Gate access and return authenticated username, or None if auth is unconfigured."""
    users_file = default_users_file(base_dir)
    gov_file = default_governance_file(base_dir)
    audit_file = default_audit_file(base_dir)

    sync_users_from_env(users_file)
    users = load_users(users_file)
    require_auth = os.environ.get("LMM_REQUIRE_AUTH") == "1"
    if not users and not require_auth:
        return None

    gov = load_governance(gov_file)
    if st.session_state.get("authenticated") and st.session_state.get("username"):
        active = st.session_state.username
        rec = users.get(active)
        if not rec or rec.get("disabled") or (gov["maintenance_mode"] and rec.get("role") != "admin"):
            for key in ("authenticated", "username", "creating", "edit_parent", "portal_view"):
                st.session_state.pop(key, None)
            st.rerun()
        return active

    st.title("🔒 Sign In")
    if gov["maintenance_mode"]:
        st.warning(gov["maintenance_message"])
    if not users:
        st.error("No users configured. Add users via `python -m db.auth add <username>`.")
        st.stop()

    with st.form("login_form"):
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Sign in")

    if submitted:
        clean_user = username.strip()
        ok, reason = verify_user_detailed(clean_user, password, users_file)
        if ok:
            role = get_user_role(clean_user, users_file)
            if gov["maintenance_mode"] and role != "admin":
                record_audit_event("login_blocked", clean_user, detail="maintenance_mode", audit_file=audit_file)
                st.error(gov["maintenance_message"])
            else:
                record_audit_event("login_success", clean_user, detail=f"role={role}", audit_file=audit_file)
                st.session_state.authenticated = True
                st.session_state.username = clean_user
                st.rerun()
        elif reason == "disabled":
            record_audit_event("login_blocked", clean_user, detail="account_disabled", audit_file=audit_file)
            st.error("Account is disabled. Contact your administrator.")
        elif reason == "locked":
            record_audit_event("login_locked", clean_user, detail="too_many_attempts", audit_file=audit_file)
            st.error("Account temporarily locked due to repeated failed attempts. Try again in 5 minutes or contact admin.")
        else:
            record_audit_event("login_failed", clean_user or "unknown", detail="invalid_credentials", audit_file=audit_file)
            st.error("Invalid username or password.")

    st.stop()


ACTIVE_USER = _require_login(BASE_DIRECTORY)
ACTIVE_ROLE = get_user_role(ACTIVE_USER, default_users_file(BASE_DIRECTORY)) if ACTIVE_USER else None
DIRECTORY = str(get_user_data_dir(ACTIVE_USER, BASE_DIRECTORY) if ACTIVE_USER else BASE_DIRECTORY)
store = Workflow(DIRECTORY)


@st.cache_resource
def get_worker(directory):
    return Worker(directory).start()


manager = None if os.environ.get("LMM_DISABLE_WORKER") == "1" else get_worker(DIRECTORY)
st.sidebar.subheader("Analysis workspace")
compact = st.sidebar.selectbox(
    "Evidence spacing", ["Compact", "Comfortable"], key="evidence_spacing",
    help="Changes display spacing only; saved analyses and results are unchanged.",
) == "Compact"
if compact:
    st.html("""<style>
        [data-testid="stMainBlockContainer"] { padding-top: 2rem; padding-bottom: 2rem; }
        [data-testid="stMain"] [data-testid="stVerticalBlock"] { gap: 14px; }
        [data-testid="stMain"] [data-testid="stExpanderDetails"] { padding: 14px; }
        [data-testid="stMain"] [data-testid="stHeading"] h3 { padding-top: .5rem; padding-bottom: .5rem; }
        [data-testid="stMain"] [data-testid="stAlert"] { padding: 10px 14px; }
        @media (max-width: 640px) {
            [data-testid="stMainBlockContainer"] { padding-left: 1rem; padding-right: 1rem; }
        }
    </style>""")
st.html(STYLE)
st.title("Mixed-model workbench")
st.caption("Guided review · data → model plan → screening → candidate review → final inference → approved export")


def evidence_table(data, **kwargs):
    kwargs.setdefault("row_height", 28 if compact else None)
    st.dataframe(data, **kwargs)


def workflow_map(position=0):
    with st.expander("How the analysis works", expanded=False):
        st.graphviz_chart('''digraph analysis {
          graph [rankdir=TB, bgcolor="transparent", nodesep=0.3, ranksep=0.35];
          node [shape=box, style="rounded,filled", fillcolor="#edf2f7", fontname="Arial", fontsize=12];
          data [label="Upload → Polars validation\\nValidate mappings and exclusions\\nStart accepts data and model plan"];
          plan [label="Freeze model plan\\nAnimal/Section hierarchy; bounded families; seed & bootstrap\\nStart → candidate screening"];
          continuous [label="Continuous outcome\\nGaussian ML + Gamma/log if positive"];
          count [label="Count outcome\\nPoisson/log + NB2/log\\nCompare dispersion and diagnostics"];
          bounded [label="Declared percent/proportion: Gaussian + beta / ordered beta\\nSuccesses/trials: beta-binomial"];
          review [label="Numerical validity → diagnostic review\\nDHARMa tests + residual plots\\nGATE 3: choose model and Proceed"];
          final [label="Gaussian: refit with REML\\nGLMM: reuse approved fit\\nSatterthwaite F / GLMM LRT or bootstrap → EMMs → Tukey (>2 groups)"];
          export [label="Review final diagnostics & effects\\nGATE 4: export approval\\nPublication violins, animal means, EMM ± SE; tables & provenance"];
          data -> plan; plan -> continuous; plan -> count; plan -> bounded; bounded -> review;
          continuous -> review; count -> review; review -> final; final -> export;
        }''', width="stretch")
        st.caption("Upload and start accepts the data and model plan. Proceed approves the chosen candidate and final export. Diagnostic warnings remain attached to provisional results; numerical failures must be resolved.")


def _warnings(notes):
    return [notes] if isinstance(notes, str) else (notes or [])


def action(fn):
    try:
        fn()
        st.rerun()
    except (ValueError, OSError) as exc:
        st.error(str(exc))


def start_revision(row):
    st.session_state.edit_parent = row["run_id"]
    st.session_state.creating = True
    st.rerun()


with st.sidebar:
    if st.button("New analysis", width="stretch"):
        st.session_state.creating = True
        st.session_state.pop("edit_parent", None)
        st.rerun()
    runs = store.list_runs()
    if not runs.is_empty():
        options = runs["run_id"].to_list()
        labels = {r["run_id"]: f"{r['filename']} · {r['status'].replace('_', ' ')} · {r['run_id'][:8]}" for r in runs.to_dicts()}
        target = st.query_params.get("run")
        index = options.index(target) if target in options else 0
        selected = st.selectbox("Saved revisions", options, index=index, format_func=labels.get)
        if st.button("Open revision", width="stretch"):
            st.query_params["run"] = selected
            st.session_state.creating = False
            st.session_state.pop("edit_parent", None)
            st.rerun()
    info = engine.runtime_info()
    if info["available"]:
        st.caption(f"R ready · {info['R']}")
    else:
        st.error(info["error"])
    if manager and manager.error:
        st.warning(manager.error)
    st.caption("Upload and start, then review the candidate model and final results.")
    if ACTIVE_USER:
        st.markdown("---")
        st.caption(f"Signed in as **{ACTIVE_USER}** ({ACTIVE_ROLE})")
        if ACTIVE_ROLE == "admin":
            st.radio(
                "Workspace View",
                ["Admin Portal", "Mixed-Model Workbench"],
                key="portal_view",
            )
        if st.button("Sign out", width="stretch"):
            record_audit_event("logout", ACTIVE_USER, audit_file=default_audit_file(BASE_DIRECTORY))
            for key in ("authenticated", "username", "creating", "edit_parent", "portal_view"):
                st.session_state.pop(key, None)
            st.query_params.clear()
            st.rerun()

if ACTIVE_ROLE == "admin" and st.session_state.get("portal_view", "Admin Portal") == "Admin Portal":
    render_admin_portal(BASE_DIRECTORY, ACTIVE_USER, info, manager.error if manager else None)
    st.stop()

run_id = st.query_params.get("run")
creating = st.session_state.get("creating", not run_id)
if creating:
    if ACTIVE_USER:
        over_quota, used_mb, quota_mb = is_over_quota(ACTIVE_USER, BASE_DIRECTORY, default_users_file(BASE_DIRECTORY))
        if over_quota:
            st.error(f"Storage quota exceeded ({used_mb} / {quota_mb} MB). Contact admin to increase quota or purge old data.")
            st.stop()
    workflow_map()
    parent = store.get(st.session_state.edit_parent) if st.session_state.get("edit_parent") else None
    st.subheader("Revise analysis" if parent else "Upload and start an analysis")
    if parent:
        st.info("Start creates a new immutable revision and accepts its displayed data and model plan. Candidate and results approvals must be completed again.")
    upload = st.file_uploader("CSV, Excel, or Parquet · maximum 200 MiB", type=["csv", "xlsx", "xls", "parquet"])
    source = None
    if upload:
        source = (upload.getvalue(), upload.name)
    elif parent:
        source = ((store.directory / "uploads" / parent["upload_id"] / "original.bin").read_bytes(),
                  next(r["filename"] for r in runs.to_dicts() if r["run_id"] == parent["run_id"]))
    if source:
        try:
            content, filename = source
            raw = read_dataset(content, filename)
            upload_controls(store, content, filename, raw, parent, evidence_table)
        except (ValueError, pl.exceptions.PolarsError, OSError) as exc:
            st.error(str(exc))


def decision(row, gate, warnings, selected_family=None):
    st.divider()
    st.subheader(f"Gate {gate} · Ready to proceed")
    for warning in warnings:
        st.warning(warning)
    label = {1: "Proceed to model plan", 2: "Proceed to screening", 3: "Proceed to final inference", 4: "Proceed to export"}[gate]
    if warnings and gate >= 3:
        st.caption("Continuing keeps these warnings attached and labels the results provisional.")
    if st.button(label, type="primary", key=f"approve-{gate}", disabled=row["engine_hash"] != engine.engine_identity()):
        action(lambda: store.approve(row["run_id"], gate, row["revision_hash"], selected_family=selected_family))


def show_table(data):
    evidence_table(report_records(data), width="stretch")
    st.caption(P_VALUE_POLICY)


def model_table(result, stage):
    models = [m for m in result.get("models", []) if m["stage"] == stage]
    entries = []
    for m in models:
        eligible = [n["aic"] for n in models if n.get("status") == "ok" and n.get("aic") is not None and n.get("aic_comparison_group") == m.get("aic_comparison_group")]
        entries.append(dict(model=m["family"], structure=m.get("random_structure", "legacy"), candidate=m.get("candidate_id", m["family"]), method=m["estimation_method"], status=m["status"],
                            recommended=m.get("recommended", m["selected"]), AIC=m.get("aic"),
                            delta_AIC=(m.get("aic") - min(eligible)) if eligible and m.get("status") == "ok" and m.get("aic") is not None else None,
                            converged=m.get("converged"), positive_Hessian=m.get("hessian_positive_definite"),
                            singular=m.get("singular_fit_warning")))
    evidence_table(entries, width="stretch")


def show_diagnostics(row, result, stage):
    for model in result.get("models", []):
        if model["stage"] != stage:
            continue
        with st.expander(f"{model['family']} · diagnostics and residual plot", expanded=False):
            d = model.get("diagnostics", {})
            show_table([dict(test=k.replace("_p_value", "").replace("_", " "), p_value=d.get(k))
                        for k in ("uniformity_p_value", "dispersion_p_value", "outliers_p_value", "overdispersion_p_value")])
            st.caption("No test rejection at 0.05 is not proof of model adequacy. Overdispersion uses a one-sided test.")
            artifacts = store.records("workflow_artifacts", row["run_id"])
            for key, label in (("residual_plot", "DHARMa residual diagnostics"), ("qq_plot", "Gaussian normal Q–Q plot"),
                               ("fitted_plot", "Gaussian residuals versus fitted"), ("check_model_plot", "performance::check_model")):
                candidates = [a for a in artifacts if Path(a["path"]).name == d.get(key) and (not model.get("evidence_attempt_id") or a["attempt_id"] == model["evidence_attempt_id"])]
                if candidates:
                    st.image(str(store.directory / candidates[-1]["path"]), caption=label, width="stretch")
            if model.get("summary_text"):
                st.code(model["summary_text"], language=None)
            if model.get("fixed_effects"):
                st.write("Fixed effects")
                show_table(model["fixed_effects"])
            if model.get("random_effects_text"):
                st.write("Random effects")
                st.code(model["random_effects_text"], language=None)
            if d.get("visual_error"):
                st.error(d["visual_error"])
            if d.get("error"):
                st.error(d["error"])
            if model.get("error"):
                st.error(model["error"])


def show_distribution(profile):
    st.write("Response summary (retained observations)")
    evidence_table([profile["response_summary"]], width="stretch")
    st.vega_lite_chart({"values": profile["histogram"]}, {
        "mark": "bar", "encoding": {
            "x": {"field": "lower", "type": "quantitative", "title": "Response", "bin": "binned"},
            "x2": {"field": "upper"},
            "y": {"field": "count", "type": "quantitative", "title": "Observations"},
            "tooltip": [{"field": x, "type": "quantitative"} for x in ("lower", "upper", "count")],
        },
    }, width="stretch")
    st.caption("15 bins. Review symmetry and right skew visually; positivity alone does not favor Gamma.")
    for title, key in (("Observations per treatment", "treatment_counts"), ("Observations per subject", "subject_counts")):
        with st.expander(title):
            evidence_table(profile[key], width="stretch")


def review_data(row, live):
    config = row["config"]
    profile = config["profile"]
    st.subheader("Review the analysis dataset")
    st.caption("Gate 1 · Confirm mappings, retained observations, and experimental grouping.")
    st.html(facts_html([("Retained observations", profile["row_count"]),
                        ("Excluded rows", profile["dropped_rows"]), ("Subjects", profile["subjects"])]))
    with st.expander("Column mappings"):
        evidence_table([dict(role=k, source_column=config[k]) for k in ("subject", "section", "fov", "treatment", "response", "successes", "trials") if config.get(k)], width="stretch")
    st.caption(f"{profile['treatments']} treatment levels · {profile['outcome_type']} outcome · subject and treatment labels are categorical.")
    frame = pl.read_parquet(store.directory / "uploads" / row["upload_id"] / "processed.parquet")
    with st.expander("Retained observation preview"):
        evidence_table(frame.head(30), width="stretch")
    if profile.get("schema_version") == 3:
        st.write(f"{profile['design']} design · {profile['sections']} Animal–Section units · {profile['fields_of_view']} FOV observations")
        for name in ("animals_per_condition", "animal_condition_counts", "section_counts"):
            with st.expander(name.replace("_", " ").capitalize()):
                evidence_table(profile[name], width="stretch")
    with st.expander("Response distribution"):
        show_distribution(profile if "histogram" in profile else distribution_summary(frame))
    for warning in config["warnings"]:
        st.warning(warning)
    with st.expander("Excluded rows and missingness", expanded=profile["dropped_rows"] > 0):
        raw = pl.read_parquet(store.directory / "uploads" / row["upload_id"] / "raw.parquet")
        evidence_table(raw.null_count(), width="stretch")
        exclusions = store.directory / "uploads" / row["upload_id"] / "exclusions.json"
        if exclusions.exists():
            evidence_table(json.loads(exclusions.read_text()), width="stretch")
        else:
            st.caption("Historical revision: exclusions are recorded in its saved profile.")
        st.caption("Source row counts the header as row 1; Excel uses the first worksheet.")
    if live and row["status"] == "data_review":
        warnings = ["Review the excluded rows before continuing."] if profile["dropped_rows"] else []
        if profile["subjects"] < 5:
            warnings.append("Few subjects can make random-effect estimates unstable.")
        decision(row, 1, warnings)


def review_plan(row, live):
    config = row["config"]
    st.subheader("Approve the model plan")
    st.caption("Gate 2 · Freeze the specification before fitting.")
    st.code(config.get("formula", "Response ~ Condition + (1 | Animal/Section)" if config.get("schema_version") == 3 else "Response ~ TX + (1 | Mouse)"), language="r")
    if config.get("candidate_families"):
        st.caption("Frozen candidate families: " + ", ".join(config["candidate_families"]))
    st.html(facts_html([("Outcome", config["outcome_type"]), ("DHARMa simulations", config["simulations"]), ("Seed", config["seed"])]))
    if config["outcome_type"] == "continuous":
        st.write("Fit Gaussian LMM with ML. Also fit Gamma/log GLMM when every response is strictly positive.")
    elif config["outcome_type"] == "bounded":
        st.write("Fit Gaussian and beta; use ordered beta when zero or one occurs. Check fitted values, EMM intervals, boundary concentration, and diagnostics. AIC is compared only within compatible families and scales.")
    elif config["outcome_type"] == "binomial_counts":
        st.write("Fit beta-binomial with the observed successes and denominators.")
    else:
        st.write("Fit both Poisson/log and NB2/log GLMMs. Review dispersion and residual diagnostics; underdispersion alone does not favor NB2.")
    st.info("Recommendations consider diagnostic tests first, with Gaussian/Poisson preferred when their tests pass. Review plots and ML AIC together, then choose the model at Gate 3.")
    st.write("All candidates use the same retained rows. A selected Gaussian is refitted with REML for final inference; a selected GLMM reuses the approved fit.")
    evidence_table([
        dict(setting="Contrasts", value="Sum to zero"),
        dict(setting="Inference", value="Gaussian: Type III F-test and EMMs with Satterthwaite df. GLMM: full-versus-null LRT; optional null parametric bootstrap." if config.get("schema_version") == 3 else "Historical Type III ANOVA; see the saved results and original provenance for the method."),
        dict(setting="Pairwise comparisons", value="Tukey adjustment; " + ("response differences" if config["additive"] else "ratios for log links; differences for Gaussian")),
        dict(setting="Bootstrap", value=f"{'Enabled' if config.get('bootstrap') else 'Disabled'}; {config.get('bootstrap_replicates', 500)} replicates; seed {config['seed']}; timeout {config.get('bootstrap_timeout', 7200)} s"),
        dict(setting="Two groups", value="Omnibus test and EMMs; no required pairwise table" if config.get("schema_version") == 3 else "Historical pairwise results retained"),
        dict(setting="Execution timeout", value=f"{config['timeout']} seconds per stage"),
    ], width="stretch")
    if live and row["status"] == "plan_review":
        decision(row, 2, [])


def execution_evidence(row, stage, attempts, events, live):
    screening = stage == "screen"
    st.subheader("Refit without Section" if stage == "refit" else "Fit and validate candidates" if screening else "Finalize the selected model")
    st.caption("Automatic stage · progress comes from the worker and R execution events.")
    relevant = sorted([a for a in attempts if a["stage"] == stage], key=lambda a: a["started_at"])
    current = relevant[-1] if relevant else None
    if current:
        active = current["status"] == "running"
        if active:
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            elapsed = max(0, int((now - current["started_at"]).total_seconds()))
            age = max(0, int((now - current["heartbeat_at"]).total_seconds()))
            bootstrapping = stage == "final" and any(e["attempt_id"] == current["attempt_id"] and e["event"] == "bootstrap_started" for e in events)
            timeout = row["config"].get("bootstrap_timeout", 7200) if bootstrapping else row["config"]["timeout"]
            st.html(facts_html([("Elapsed", f"{elapsed} s"), ("Last heartbeat", f"{age} s ago"), ("Bootstrap timeout" if bootstrapping else "Timeout", f"{timeout} s")]))
            if age > 15:
                st.warning("Worker heartbeat is stale. Execution progress is uncertain; a restart will mark this attempt interrupted.")
        else:
            st.write(f"Attempt status: **{current['status']}**")
        milestones = [e for e in events if e["attempt_id"] == current["attempt_id"]]
        if milestones:
            bootstrap_events = [e for e in milestones if e["event"] == "bootstrap_progress"]
            if bootstrap_events:
                parts = bootstrap_events[-1]["detail"].split()
                st.progress(int(parts[0]) / int(parts[2]), text=bootstrap_events[-1]["detail"])
            latest = milestones[-1]
            st.info(f"Latest checkpoint: {latest['event'].replace('_', ' ')} · {latest['detail']}")
            evidence_table([dict(recorded_at=e["created_at"], checkpoint=e["event"].replace("_", " "), detail=e["detail"]) for e in milestones], width="stretch")
        if not screening and row.get("approved_family"):
            st.caption(f"Approved model: {row['approved_family']}")
    else:
        st.info("Queued for the local worker. No execution has started yet.")
    if live and row["status"] in ACTIVE:
        st.caption("You can leave this page and reopen this saved revision. Model fitting has no reliable percentage; the bar above counts completed workflow stages only.")
        if st.button("Cancel execution", key=f"cancel-{row['run_id']}"):
            action(lambda: store.cancel(row["run_id"]))
    elif row.get("screening" if screening else "final_result"):
        st.success("Execution evidence saved. Continue to the review stage to inspect it.")

    if stage == "final" and row.get("final_result") and row["final_result"].get("status") != "completed":
        incomplete = row["final_result"]
        if incomplete.get("inference_error"):
            st.error(incomplete["inference_error"])
        for note in _warnings(incomplete.get("warnings", [])):
            st.warning(note)
        with st.expander("Saved evidence from the incomplete final fit"):
            model_table(incomplete, "final")
            show_diagnostics(row, incomplete, "final")


def diagnostic_summary(model):
    diagnostics = model.get("diagnostics", {})
    st.html(facts_html([(label, format_p_value(diagnostics.get(key))) for label, key in (
        ("Uniformity p", "uniformity_p_value"), ("Dispersion p", "dispersion_p_value"), ("Outliers p", "outliers_p_value"))]))
    st.caption(P_VALUE_POLICY)
    st.caption("No test rejection at 0.05 is not proof of model adequacy. Review the residual plots and experimental design.")


def review_candidates(row, live):
    result = row["screening"]
    if not result:
        st.info("Candidate evidence is not available yet.")
        return
    st.subheader("Review candidate evidence")
    st.caption("Gate 3 · Assess numerical validity, diagnostics, and the proposed selection.")
    recommended = result.get("recommended_candidate_id") or result.get("recommended_family", result.get("selected_family"))
    options = eligible_families(result)
    family = row.get("approved_candidate_id") or row.get("approved_family") or result.get("selected_candidate_id") or result.get("selected_family")
    if live and row["status"] == "model_review" and options:
        family = st.selectbox("Model for final inference", options,
                              index=options.index(recommended) if recommended in options else 0,
                              key=f"chosen-{row['run_id']}", format_func=lambda value: next((f"{m['family']} · {m.get('random_structure', 'legacy')} · {value[:8]}" for m in result["models"] if m.get("candidate_id", m["family"]) == value), value))
    if recommended:
        st.caption(f"Recommended: {recommended}" + (f" · Approved: {row['approved_family']}" if row.get("approved_family") else ""))
    if result.get("recommendation_reason"):
        st.info(result["recommendation_reason"])
    model_table(result, "screening")
    for candidate in result["models"]:
        if candidate.get("random_effects"):
            with st.expander(f"{candidate['family']} · {candidate.get('random_structure')} variances"):
                show_table(candidate["random_effects"])
        if candidate.get("section_refit_eligible"):
            st.warning(candidate.get("section_refit_reason", "Section variance is negligible."))
            if live and row["status"] in {"model_review", "blocked"} and st.button("Refit without section", key=f"refit-{candidate['candidate_id']}"):
                action(lambda: store.request_refit(row["run_id"], candidate["candidate_id"], row["revision_hash"]))
    model = next((m for m in result["models"] if m.get("candidate_id", m["family"]) == family and m["stage"] == "screening"), None)
    if model:
        st.write(f"**Reviewing: {family}**")
        diagnostic_summary(model)
    st.caption("For Gamma, assess positive right-skewed responses and improved diagnostics. For NB2, assess overdispersion and improved diagnostics/AIC. No numerical skewness or AIC-difference cutoff is imposed.")
    show_diagnostics(row, with_selection(result, family) if family else result, "screening")
    if "histogram" in row["config"]["profile"]:
        with st.expander("Response distribution and group counts"):
            show_distribution(row["config"]["profile"])
    for note in _warnings(result.get("warnings", [])):
        st.caption(note)
    if not options:
        st.error("No candidate has complete diagnostic evidence and numerical validity. Revise the model plan before continuing.")
    if live and row["status"] == "model_review" and options:
        hard, warnings = assessment(with_selection(result, family), "screening")
        for error in hard:
            st.error(error)
        if not hard:
            decision(row, 3, warnings, selected_family=family)


def review_results(row, live):
    result = row["final_result"]
    if not result:
        st.info("Final inference is not available yet.")
        return
    st.subheader("Review final inference")
    st.caption("Gate 4 · Review final diagnostics, effect scales, and the export evidence.")
    models = [m for m in result.get("models", []) if m.get("stage") == "final" and m.get("selected")]
    if models:
        st.write(f"**{models[0]['family']} · {models[0]['estimation_method']}**")
        diagnostic_summary(models[0])
    st.caption("Final Gaussian REML AIC is not part of ML candidate ranking. EMMs condition on a zero random effect.")
    for key, label in [("emmeans", "Estimated marginal means"), ("pairwise", f"Pairwise comparisons — {result.get('pairwise_scale', '')}"), ("anova", result.get("primary_test", {}).get("method", "Type III ANOVA"))]:
        if result.get(key):
            st.write(label)
            show_table(result[key])
    if result.get("methods_text"):
        with st.expander("Methods and sample sizes"):
            st.write(result["methods_text"])
            show_table(result.get("sample_sizes", []))
            if result.get("bootstrap"):
                st.json({k: v for k, v in result["bootstrap"].items() if k != "statistics"})
    show_diagnostics(row, result, "final")
    if result.get("schema_version") == 3 and result.get("status") == "completed":
        figure_builder(store, row, live)
    if live and row["status"] == "results_review":
        hard, warnings = assessment(result, "final")
        if row["provisional"]:
            warnings.append("The earlier provisional decision and limitations remain attached to this result.")
        for error in hard:
            st.error(error)
        if not hard:
            decision(row, 4, warnings)
    if row["status"] == "approved":
        st.success("Provisional export approved" if row["provisional"] else "Export approved")
        st.caption("Bundle: result tables, diagnostic plots, decisions, frozen settings, and provenance.")
        try:
            bundle = store.export(row["run_id"], row["revision_hash"], st.session_state.get(f"figure-selected-{row['run_id']}"))
            st.download_button("Download approved analysis bundle", bundle,
                               f"{'provisional-' if row['provisional'] else ''}analysis-{row['run_id'][:8]}.zip", "application/zip")
        except (ValueError, OSError) as exc:
            st.error(str(exc))


@st.fragment(run_every=1)
def workspace(run_id):
    try:
        row = store.get(run_id)
    except ValueError as exc:
        st.error(str(exc)); return
    status = row["status"]
    approvals = store.records("workflow_approvals", run_id)
    attempts = store.records("workflow_attempts", run_id)
    events = sorted(store.records("workflow_events", run_id), key=lambda e: e["created_at"])
    position, completed, stages = stage_state(row, approvals, attempts)
    key = f"guided-view-{run_id}"
    if st.session_state.get(f"{key}-status") != status:
        st.session_state[key] = position
        st.session_state[f"{key}-status"] = status
    view = st.session_state.get(key, position)
    if view not in range(6) or not stages[view]["available"]:
        view = position
        st.session_state[key] = view
    filename = row["filename"]
    profile = row["config"]["profile"]
    badge = "Export approved" if status == "approved" else stages[position]["status"]
    if row["provisional"]:
        badge += " · Provisional"
    tone = "danger" if status in PROBLEMS else "warning" if row["provisional"] else "good" if status == "approved" else "neutral"
    context = f"{profile['row_count']} retained observations · {profile['subjects']} animals · {profile['treatments']} conditions"
    if profile.get("sections"):
        context += f" · {profile['sections']} sections"
    st.html(summary_html(filename, context + f" · Revision {run_id[:8]}", badge, tone))
    st.progress(completed / 6, text=f"{completed} of 6 workflow stages complete · saved review decisions and execution evidence")
    if row["engine_hash"] != engine.engine_identity():
        st.warning("This revision used an earlier analysis engine. Its evidence is preserved; create a new revision to use the updated protocol.")
    rail, content = st.columns([1, 3.5], gap="large")
    with rail, st.container(key="guided-stage-rail"):
        st.caption("GUIDED REVIEW")
        for item in stages:
            i = item["index"]
            symbol = "✓" if item["complete"] else str(i + 1)
            if st.button(f"{symbol} · {item['title']}", key=f"navigate-{run_id}-{i}",
                         disabled=not item["available"], type="primary" if view == i else "secondary", width="stretch"):
                st.session_state[key] = i
                st.rerun()
            st.caption(f"{item['role']} · {item['status']}")
        if view != position and st.button("Return to current stage", width="stretch"):
            st.session_state[key] = position
            st.rerun()
    with content, st.container(key="guided-stage-content"):
        live = view == position
        if not live:
            st.info("Viewing saved evidence. Navigation does not change approvals or start an analysis.")
        if status in PROBLEMS or status == "superseded":
            st.error(row["error"] or status.replace("_", " ").capitalize())
            if live and status in {"failed", "cancelled", "interrupted"} and st.button("Retry from approved boundary"):
                action(lambda: store.retry(run_id, row["revision_hash"]))
            if status == "superseded":
                st.info("This snapshot is retained for audit. Its approvals cannot authorize another revision.")
        if view == 0:
            review_data(row, live)
        elif view == 1:
            review_plan(row, live)
        elif view in (2, 4):
            execution_evidence(row, "screen" if view == 2 else "final", attempts, events, live)
        elif view == 3:
            if row.get("pending_operation") or row["status"].startswith("refit_"):
                execution_evidence(row, "refit", attempts, events, live)
            review_candidates(row, live)
        else:
            review_results(row, live)
        st.divider()
        if status not in ACTIVE and status != "superseded":
            if st.button("Revise inputs or model settings"):
                start_revision(row)
        with st.expander("Decision history and frozen settings"):
            evidence_table([{k: record[k] for k in ("gate", "created_at", "rationale")}
                            for record in sorted(approvals, key=lambda a: a["gate"])], width="stretch")
            st.caption(f"Revision fingerprint: {row['revision_hash']}")
            st.json(row["config"])
        with st.expander("Progress events and execution logs"):
            evidence_table([{k: e[k] for k in ("created_at", "event", "detail")} for e in events], width="stretch")
            for attempt in attempts:
                st.caption(f"{attempt['stage']} · {attempt['status']} · {attempt['attempt_id'][:8]}")
                log = store.directory / attempt["directory"] / "stderr.log"
                if log.exists():
                    st.code(log.read_text()[-6000:] or "No stderr messages.", language=None)
        workflow_map()


if run_id and not creating:
    workspace(run_id)
with st.expander("Earlier one-shot analysis history"):
    evidence_table(store.history(legacy_only=True), width="stretch")
    st.caption("Earlier runs and CLI runs have no approval chain; their history is retained.")
