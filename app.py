"""
LMM/GLMM Data Pipeline — Streamlit Web UI

Lightweight local web interface for dataset upload, variable assignment,
parameter configuration, and automated statistical analysis.
"""

import io
import json
import logging
import sys
from pathlib import Path

import polars as pl
import streamlit as st

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent))

from db.auth import load_users, sync_users_from_env, verify_user
from db.database import DatabaseManager, get_user_db_path
from pipeline.preprocessing import PreprocessingPipeline, OutcomeType
from r_engine.executor import RExecutor, AnalysisResult

# ── Logging Configuration ───────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    handlers=[logging.StreamHandler()],
)
logger = logging.getLogger(__name__)

# ── Page Configuration ───────────────────────────────────────────────────────
st.set_page_config(
    page_title="LMM/GLMM Data Pipeline",
    page_icon="🔬",
    layout="wide",
    initial_sidebar_state="expanded",
)


def _require_login() -> None:
    """Gate access behind multi-user authentication."""
    if st.session_state.get("authenticated") and st.session_state.get("username"):
        return

    sync_users_from_env()
    st.title("🔒 Sign In")
    if not load_users():
        st.error("No users configured. Add users via `python -m db.auth add <username>`.")
        st.stop()

    with st.form("login_form"):
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Sign in")

    if submitted:
        clean_user = username.strip()
        if verify_user(clean_user, password):
            st.session_state.authenticated = True
            st.session_state.username = clean_user
            st.rerun()
        st.error("Invalid username or password.")

    st.stop()


_require_login()

# ── Session State Initialization ─────────────────────────────────────────────
if "db" not in st.session_state:
    user_db_path = get_user_db_path(st.session_state.username)
    st.session_state.db = DatabaseManager(db_path=user_db_path)
    st.session_state.db.initialize_schema()

if "pipeline" not in st.session_state:
    st.session_state.pipeline = PreprocessingPipeline()


@st.cache_data(show_spinner=False)
def _parse_uploaded_file(raw_bytes: bytes, filename: str) -> pl.DataFrame:
    """Parse an uploaded dataset once per unique file payload."""
    return PreprocessingPipeline().read_file_from_bytes(raw_bytes, filename)


@st.cache_data(show_spinner=False)
def _get_missingness_profile_cached(raw_bytes: bytes, filename: str) -> pl.DataFrame:
    """Compute missingness profile once per unique file payload."""
    df = _parse_uploaded_file(raw_bytes, filename)
    return PreprocessingPipeline().get_missingness_profile(df)


@st.cache_resource
def _get_r_executor(r_executable: str) -> RExecutor:
    """Cache RExecutor initialization across reruns."""
    return RExecutor(r_executable=r_executable)


@st.cache_resource
def _check_r_packages(r_executable: str) -> dict[str, bool]:
    """Cache R package availability check so Rscript is not spawned every run."""
    return _get_r_executor(r_executable).check_packages()

if "raw_df" not in st.session_state:
    st.session_state.raw_df = None

if "preprocess_result" not in st.session_state:
    st.session_state.preprocess_result = None

if "analysis_result" not in st.session_state:
    st.session_state.analysis_result = None

if "upload_id" not in st.session_state:
    st.session_state.upload_id = None


# ══════════════════════════════════════════════════════════════════════════════
# SIDEBAR
# ══════════════════════════════════════════════════════════════════════════════

with st.sidebar:
    st.title("🔬 LMM/GLMM Pipeline")
    st.markdown("---")
    
    # Pipeline Status
    st.subheader("Pipeline Status")
    status_items = {
        "📁 Data Loaded": st.session_state.raw_df is not None,
        "⚙️ Preprocessed": st.session_state.preprocess_result is not None,
        "📊 Analysis Complete": st.session_state.analysis_result is not None,
    }
    for label, done in status_items.items():
        st.markdown(f"{'✅' if done else '⬜'} {label}")
    
    st.markdown("---")
    
    # Upload History
    st.subheader("Upload History")
    try:
        history = st.session_state.db.get_upload_history()
        if history.height > 0:
            for row in history.iter_rows(named=True):
                st.caption(f"📄 {row['filename']} ({row['row_count']} rows)")
        else:
            st.caption("No uploads yet")
    except Exception:
        st.caption("No uploads yet")
    
    st.markdown("---")
    st.caption(f"Signed in as **{st.session_state.username}**")
    st.caption("Built with Polars • DuckDB • R")
    if st.button("Sign out", use_container_width=True):
        if "db" in st.session_state and st.session_state.db is not None:
            st.session_state.db.close()
        for key in (
            "authenticated",
            "username",
            "db",
            "raw_df",
            "preprocess_result",
            "analysis_result",
            "upload_id",
            "uploaded_filename",
            "_loaded_file_key",
            "_loaded_file_bytes",
        ):
            st.session_state.pop(key, None)
        st.rerun()


# ══════════════════════════════════════════════════════════════════════════════
# MAIN CONTENT
# ══════════════════════════════════════════════════════════════════════════════

st.title("🧬 LMM/GLMM Data Analysis Pipeline")
st.markdown(
    "Upload experimental data, configure variables, and run automated "
    "Linear Mixed Model or Generalized Linear Mixed Model analysis with "
    "full diagnostics."
)

# ── Tab Layout ───────────────────────────────────────────────────────────────
tab_upload, tab_config, tab_analysis, tab_results = st.tabs(
    ["📁 Upload & Preview", "⚙️ Configure", "🔬 Analysis", "📊 Results"]
)

# ══════════════════════════════════════════════════════════════════════════════
# TAB 1: Upload & Preview
# ══════════════════════════════════════════════════════════════════════════════
with tab_upload:
    st.header("Data Upload & Preview")

    uploaded_file = st.file_uploader(
        "Upload your dataset",
        type=["csv", "xlsx", "xls", "parquet"],
        help="Supported formats: CSV, Excel (.xlsx/.xls), Parquet. Max 200MB.",
    )

    if uploaded_file is not None:
        try:
            file_key = (uploaded_file.name, uploaded_file.size)
            if st.session_state.get("_loaded_file_key") != file_key:
                raw_bytes = uploaded_file.getvalue()
                df = _parse_uploaded_file(raw_bytes, uploaded_file.name)
                st.session_state.raw_df = df
                st.session_state.uploaded_filename = uploaded_file.name
                st.session_state.uploaded_file_size = len(raw_bytes)
                st.session_state._loaded_file_bytes = raw_bytes
                st.session_state._loaded_file_key = file_key

                # Reset downstream state only when a new file is uploaded
                st.session_state.preprocess_result = None
                st.session_state.analysis_result = None
            else:
                raw_bytes = st.session_state._loaded_file_bytes
                df = st.session_state.raw_df

            st.success(
                f"✅ Loaded **{uploaded_file.name}**: "
                f"{df.height} rows × {df.width} columns"
            )

            # Data Preview
            col1, col2 = st.columns([2, 1])
            with col1:
                st.subheader("Data Preview (first 20 rows)")
                st.dataframe(df.head(20).to_pandas(), use_container_width=True)

            with col2:
                st.subheader("Column Types")
                type_info = pl.DataFrame({
                    "Column": df.columns,
                    "Type": [str(df[c].dtype) for c in df.columns],
                    "Nulls": [df[c].null_count() for c in df.columns],
                    "Unique": [df[c].n_unique() for c in df.columns],
                })
                st.dataframe(type_info.to_pandas(), use_container_width=True)

            # Missingness Profile
            st.subheader("Missingness Profile")
            miss_profile = _get_missingness_profile_cached(raw_bytes, uploaded_file.name)
            miss_with_nulls = miss_profile.filter(pl.col("null_count") > 0)
            if miss_with_nulls.height > 0:
                st.warning("⚠️ Missing values detected:")
                st.dataframe(miss_with_nulls.to_pandas(), use_container_width=True)
            else:
                st.info("✅ No missing values detected")

        except Exception as e:
            st.error(f"❌ Error loading file: {e}")
            logger.exception("File upload error")

# ══════════════════════════════════════════════════════════════════════════════
# TAB 2: Configure Variables
# ══════════════════════════════════════════════════════════════════════════════
with tab_config:
    st.header("Variable Configuration")

    if st.session_state.raw_df is None:
        st.info("👆 Upload a dataset first in the **Upload & Preview** tab.")
    else:
        df = st.session_state.raw_df
        columns = df.columns

        st.markdown("### Variable Mapping")
        col1, col2, col3 = st.columns(3)

        with col1:
            subject_col = st.selectbox(
                "🐭 Random Effect (Subject/Grouping)",
                options=columns,
                help="Select the subject or grouping variable (e.g., Mouse ID)",
            )

        with col2:
            treatment_col = st.selectbox(
                "💊 Fixed Effect (Treatment/Group)",
                options=[c for c in columns if c != subject_col],
                help="Select the treatment or group variable (e.g., TX)",
            )

        with col3:
            remaining_cols = [c for c in columns if c not in (subject_col, treatment_col)]
            response_col = st.selectbox(
                "📏 Response Variable",
                options=remaining_cols,
                help="Select the response/outcome variable to analyze",
            )

        # Outcome Type
        st.markdown("### Outcome Classification")
        auto_detect = st.toggle("Auto-detect outcome type", value=True)

        if not auto_detect:
            outcome_override = st.radio(
                "Outcome Type",
                options=["Continuous", "Discrete (Count)"],
                horizontal=True,
            )
            outcome_type = (
                OutcomeType.CONTINUOUS
                if outcome_override == "Continuous"
                else OutcomeType.DISCRETE
            )
        else:
            outcome_type = None

        # Data Type Warnings
        st.markdown("### Data Type Checks")
        for col_name, role in [(subject_col, "Subject"), (treatment_col, "Treatment")]:
            dtype = df[col_name].dtype
            if dtype in (pl.Int8, pl.Int16, pl.Int32, pl.Int64,
                         pl.UInt8, pl.UInt16, pl.UInt32, pl.UInt64):
                st.warning(
                    f"⚠️ **{col_name}** ({role}) has integer type `{dtype}`. "
                    f"It will be auto-coerced to a categorical factor."
                )
            else:
                st.success(f"✅ **{col_name}** ({role}): `{dtype}`")

        # Run Preprocessing
        st.markdown("---")
        if st.button("🚀 Run Preprocessing", type="primary", use_container_width=True):
            with st.spinner("Running preprocessing pipeline..."):
                try:
                    result = st.session_state.pipeline.run(
                        df=df,
                        subject_col=subject_col,
                        treatment_col=treatment_col,
                        response_col=response_col,
                        outcome_type=outcome_type,
                        standardize_names=True,
                    )
                    st.session_state.preprocess_result = result

                    # Log to database
                    file_type = Path(st.session_state.uploaded_filename).suffix.lstrip(".")
                    upload_id = st.session_state.db.log_upload(
                        filename=st.session_state.uploaded_filename,
                        row_count=result.df.height,
                        column_count=result.df.width,
                        file_size_bytes=st.session_state.uploaded_file_size,
                        file_type=file_type,
                    )
                    st.session_state.upload_id = upload_id

                    # Store measurements
                    st.session_state.db.store_measurements(
                        upload_id=upload_id,
                        df=result.df,
                        subject_col=result.subject_col,
                        treatment_col=result.treatment_col,
                        response_col=result.response_col,
                        outcome_type=result.outcome_type.value,
                    )

                    st.success("✅ Preprocessing complete!")

                    # Show warnings
                    if result.warnings:
                        for w in result.warnings:
                            st.warning(f"⚠️ {w}")

                    # Show distribution profile
                    st.markdown("### Distribution Profile")
                    prof = result.profile
                    metric_cols = st.columns(4)
                    metric_cols[0].metric("Mean", f"{prof.mean:.3f}")
                    metric_cols[1].metric("Std Dev", f"{prof.std_dev:.3f}")
                    metric_cols[2].metric("Skewness", f"{prof.skewness:.3f}")
                    metric_cols[3].metric("N", f"{prof.n_obs}")

                    col1, col2 = st.columns(2)
                    with col1:
                        st.markdown(f"**Outcome Type:** `{prof.outcome_type.value}`")
                        st.markdown(f"**All Positive:** {'Yes' if prof.all_positive else 'No'}")
                        st.markdown(f"**Integer-Valued:** {'Yes' if prof.is_integer_valued else 'No'}")
                    with col2:
                        if prof.overdispersion_ratio is not None:
                            st.markdown(f"**Overdispersion Ratio (σ²/μ):** `{prof.overdispersion_ratio:.3f}`")
                            st.markdown(f"**Overdispersed:** {'🔴 Yes' if prof.is_overdispersed else '🟢 No'}")
                        st.markdown(f"**Recommended Models:** {', '.join(prof.recommended_families)}")

                except Exception as e:
                    st.error(f"❌ Preprocessing failed: {e}")
                    logger.exception("Preprocessing error")

# ══════════════════════════════════════════════════════════════════════════════
# TAB 3: Run Analysis
# ══════════════════════════════════════════════════════════════════════════════
with tab_analysis:
    st.header("Statistical Analysis")

    if st.session_state.preprocess_result is None:
        st.info("👆 Run preprocessing first in the **Configure** tab.")
    else:
        result = st.session_state.preprocess_result
        st.markdown(
            f"**Ready to analyze:** `{result.response_col}` ~ "
            f"`{result.treatment_col}` + (1 | `{result.subject_col}`)"
        )
        st.markdown(f"**Analysis Branch:** {'Branch A (Continuous)' if result.outcome_type == OutcomeType.CONTINUOUS else 'Branch B (Discrete)'}")
        st.markdown(f"**Candidate Models:** {', '.join(result.profile.recommended_families)}")

        st.markdown("---")

        # Analysis settings
        with st.expander("⚙️ Advanced Settings", expanded=False):
            timeout = st.slider("R execution timeout (seconds)", 60, 600, 300)
            r_executable = st.text_input("Rscript path", value="Rscript")

        if st.button("🧪 Run Statistical Analysis", type="primary", use_container_width=True):
            with st.spinner("Running R statistical engine... This may take a few minutes."):
                try:
                    executor = _get_r_executor(r_executable)
                    
                    # Check packages first (cached)
                    pkg_status = _check_r_packages(r_executable)
                    missing = [p for p, installed in pkg_status.items() if not installed]
                    if missing:
                        st.error(
                            f"❌ Missing R packages: {', '.join(missing)}. "
                            f"Install them with: install.packages(c({', '.join(repr(p) for p in missing)}))"
                        )
                    else:
                        analysis = executor.run_analysis(
                            df=result.df,
                            treatment_var=result.treatment_col,
                            subject_var=result.subject_col,
                            response_var=result.response_col,
                            outcome_type=result.outcome_type.value,
                            timeout=timeout,
                        )
                        st.session_state.analysis_result = analysis

                        # Log models to database
                        _log_analysis_to_db(analysis, st.session_state.upload_id, result.response_col)

                        st.success(
                            f"✅ Analysis complete! Selected model: **{analysis.selected_model}**"
                        )

                        # Show R console output
                        with st.expander("📝 R Console Output"):
                            st.code(analysis.r_stdout, language="r")
                            if analysis.r_stderr:
                                st.code(analysis.r_stderr, language="text")

                except Exception as e:
                    st.error(f"❌ Analysis failed: {e}")
                    logger.exception("Analysis error")


def _log_analysis_to_db(analysis: AnalysisResult, upload_id: str, response_name: str):
    """Log all analysis results to the DuckDB database."""
    db = st.session_state.db

    for name, model in analysis.models.items():
        model_run_id = db.log_model_run(
            upload_id=upload_id,
            response_name=response_name,
            model_family=model.family,
            model_formula=model.formula,
            estimation_method=model.estimation_method,
            aic=model.aic,
            bic=model.bic,
            log_likelihood=model.log_likelihood,
            hessian_positive_definite=model.hessian_positive_definite,
            singular_fit_warning=model.singular_fit_warning,
            convergence_code=model.convergence_code,
            selected_model=model.selected,
        )

        # Log DHARMa diagnostics
        if model.dharma:
            db.log_diagnostics(
                model_run_id=model_run_id,
                uniformity_ks_statistic=model.dharma.get("uniformity_ks_statistic"),
                uniformity_p_value=model.dharma.get("uniformity_p_value"),
                dispersion_statistic=model.dharma.get("dispersion_statistic"),
                dispersion_p_value=model.dharma.get("dispersion_p_value"),
                outlier_count=model.dharma.get("outlier_count"),
                outliers_p_value=model.dharma.get("outliers_p_value"),
                zero_inflation_p_value=model.dharma.get("zero_inflation_p_value"),
                overall_pass=model.dharma.get("overall_pass"),
            )

        # If this is the selected model, log ANOVA & EMMs
        if model.selected and analysis.anova:
            anova = analysis.anova
            if "terms" in anova:
                for i, term in enumerate(anova["terms"]):
                    db.log_anova_emmeans(
                        model_run_id=model_run_id,
                        term=term,
                        test_type="TypeIII_Anova",
                        statistic_name=anova.get("statistic_name"),
                        statistic_value=(
                            anova["statistic_values"][i]
                            if anova.get("statistic_values") and i < len(anova["statistic_values"])
                            else None
                        ),
                        num_df=(
                            anova["num_df"][i]
                            if anova.get("num_df") and i < len(anova["num_df"])
                            else None
                        ),
                        den_df=(
                            anova["den_df"][i]
                            if anova.get("den_df") and i < len(anova["den_df"])
                            else None
                        ),
                        p_value=(
                            anova["p_values"][i]
                            if anova.get("p_values") and i < len(anova["p_values"])
                            else None
                        ),
                        emm_json=json.dumps(analysis.emmeans) if analysis.emmeans else None,
                        pairwise_json=json.dumps(analysis.pairwise) if analysis.pairwise else None,
                    )

        if model.selected:
            db.mark_selected_model(model_run_id)


# ══════════════════════════════════════════════════════════════════════════════
# TAB 4: Results
# ══════════════════════════════════════════════════════════════════════════════
with tab_results:
    st.header("Analysis Results")

    if st.session_state.analysis_result is None:
        st.info("👆 Run the analysis first in the **Analysis** tab.")
    else:
        analysis = st.session_state.analysis_result

        # ── Model Comparison Summary ──
        st.subheader("📊 Model Comparison")

        model_rows = []
        for name, model in analysis.models.items():
            model_rows.append({
                "Model": name,
                "AIC": f"{model.aic:.2f}" if model.aic else "N/A",
                "BIC": f"{model.bic:.2f}" if model.bic else "N/A",
                "LogLik": f"{model.log_likelihood:.2f}" if model.log_likelihood else "N/A",
                "Hessian PD": "✅" if model.hessian_positive_definite else "❌" if model.hessian_positive_definite is False else "?",
                "Singular": "⚠️" if model.singular_fit_warning else "✅" if model.singular_fit_warning is False else "?",
                "Selected": "⭐" if model.selected else "",
            })

        if model_rows:
            st.dataframe(
                pl.DataFrame(model_rows).to_pandas(),
                use_container_width=True,
                hide_index=True,
            )

        st.markdown(f"**Selected Model:** `{analysis.selected_model}` (estimation: {analysis.final_estimation})")

        # ── DHARMa Diagnostics ──
        st.subheader("🔍 DHARMa Diagnostics (Selected Model)")
        if analysis.final_dharma:
            dharma = analysis.final_dharma
            dcols = st.columns(4)
            dcols[0].metric(
                "Uniformity p",
                f"{dharma.get('uniformity_p_value', 'N/A'):.4f}"
                if dharma.get("uniformity_p_value") is not None else "N/A",
            )
            dcols[1].metric(
                "Dispersion p",
                f"{dharma.get('dispersion_p_value', 'N/A'):.4f}"
                if dharma.get("dispersion_p_value") is not None else "N/A",
            )
            dcols[2].metric(
                "Outliers p",
                f"{dharma.get('outliers_p_value', 'N/A'):.4f}"
                if dharma.get("outliers_p_value") is not None else "N/A",
            )
            dcols[3].metric(
                "Overall",
                "✅ PASS" if dharma.get("overall_pass") else "❌ FAIL"
                if dharma.get("overall_pass") is not None else "N/A",
            )

        # ── ANOVA Results ──
        st.subheader("📈 Type III ANOVA")
        if analysis.anova and "terms" in analysis.anova:
            anova = analysis.anova
            anova_rows = []
            for i, term in enumerate(anova["terms"]):
                row = {"Term": term}
                if anova.get("statistic_values"):
                    val = anova["statistic_values"][i] if i < len(anova["statistic_values"]) else None
                    row[anova.get("statistic_name", "Statistic")] = f"{val:.4f}" if val is not None else "N/A"
                if anova.get("num_df"):
                    val = anova["num_df"][i] if i < len(anova["num_df"]) else None
                    row["Df"] = f"{val:.0f}" if val is not None else "N/A"
                if anova.get("p_values"):
                    val = anova["p_values"][i] if i < len(anova["p_values"]) else None
                    row["p-value"] = f"{val:.6f}" if val is not None else "N/A"
                    if val is not None:
                        row["Sig"] = "***" if val < 0.001 else "**" if val < 0.01 else "*" if val < 0.05 else "ns"
                anova_rows.append(row)
            
            st.dataframe(
                pl.DataFrame(anova_rows).to_pandas(),
                use_container_width=True,
                hide_index=True,
            )
        elif analysis.anova and "error" in analysis.anova:
            st.error(f"ANOVA failed: {analysis.anova['error']}")

        # ── Estimated Marginal Means ──
        st.subheader("📊 Estimated Marginal Means")
        if analysis.emmeans and not isinstance(analysis.emmeans, dict):
            try:
                import pandas as pd
                emm_df = pd.DataFrame(analysis.emmeans)
                st.dataframe(emm_df, use_container_width=True, hide_index=True)
            except Exception as e:
                st.json(analysis.emmeans)
        elif analysis.emmeans:
            st.json(analysis.emmeans)

        # ── Pairwise Contrasts ──
        st.subheader("🔀 Pairwise Contrasts (Tukey-adjusted)")
        if analysis.pairwise and not isinstance(analysis.pairwise, dict):
            try:
                import pandas as pd
                pw_df = pd.DataFrame(analysis.pairwise)
                st.dataframe(pw_df, use_container_width=True, hide_index=True)
            except Exception as e:
                st.json(analysis.pairwise)
        elif analysis.pairwise:
            st.json(analysis.pairwise)

        # ── Raw JSON Results ──
        with st.expander("🗃️ Raw JSON Results"):
            st.json(analysis.raw_json)

        # ── Download Results ──
        st.markdown("---")
        st.subheader("💾 Export Results")
        if analysis.raw_json:
            st.download_button(
                label="📥 Download Full Results (JSON)",
                data=json.dumps(analysis.raw_json, indent=2, default=str),
                file_name="lmm_glmm_results.json",
                mime="application/json",
            )
