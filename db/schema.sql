-- LMM/GLMM Data Pipeline - DuckDB Schema
-- Analytical storage for experimental datasets and model results

-- 1. Raw Ingestion Log
CREATE TABLE IF NOT EXISTS stg_uploads (
    upload_id VARCHAR PRIMARY KEY,
    filename VARCHAR NOT NULL,
    uploaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    row_count INTEGER NOT NULL,
    column_count INTEGER NOT NULL,
    file_size_bytes BIGINT,
    file_type VARCHAR NOT NULL  -- 'csv', 'xlsx', 'parquet'
);

-- 2. Cleaned Observation Table
CREATE TABLE IF NOT EXISTS fact_measurements (
    measurement_id VARCHAR PRIMARY KEY,
    upload_id VARCHAR REFERENCES stg_uploads(upload_id),
    subject_id VARCHAR NOT NULL,
    treatment VARCHAR NOT NULL,
    response_name VARCHAR NOT NULL,
    response_value DOUBLE NOT NULL,
    outcome_type VARCHAR NOT NULL  -- 'continuous' or 'discrete'
);

-- 3. Model Runs & Fit Metadata
CREATE TABLE IF NOT EXISTS dim_model_runs (
    model_run_id VARCHAR PRIMARY KEY,
    upload_id VARCHAR REFERENCES stg_uploads(upload_id),
    response_name VARCHAR NOT NULL,
    model_family VARCHAR NOT NULL,  -- 'Gaussian_LMM', 'Gamma_GLMM', 'Poisson_GLMM', 'NegBinomial_GLMM'
    model_formula VARCHAR NOT NULL,
    estimation_method VARCHAR NOT NULL,  -- 'ML' or 'REML'
    aic DOUBLE,
    bic DOUBLE,
    log_likelihood DOUBLE,
    hessian_positive_definite BOOLEAN,
    singular_fit_warning BOOLEAN,
    convergence_code INTEGER,
    selected_model BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 4. DHARMa Diagnostic Metrics
CREATE TABLE IF NOT EXISTS fact_model_diagnostics (
    diagnostic_id VARCHAR PRIMARY KEY,
    model_run_id VARCHAR REFERENCES dim_model_runs(model_run_id),
    uniformity_ks_statistic DOUBLE,
    uniformity_p_value DOUBLE,
    dispersion_statistic DOUBLE,
    dispersion_p_value DOUBLE,
    outlier_count INTEGER,
    outliers_p_value DOUBLE,
    zero_inflation_p_value DOUBLE,
    overall_pass BOOLEAN,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 5. ANOVA & EMMs Results
CREATE TABLE IF NOT EXISTS fact_anova_emmeans (
    result_id VARCHAR PRIMARY KEY,
    model_run_id VARCHAR REFERENCES dim_model_runs(model_run_id),
    term VARCHAR NOT NULL,
    test_type VARCHAR NOT NULL,  -- 'TypeIII_Anova'
    statistic_name VARCHAR,  -- 'Chisq' or 'F'
    statistic_value DOUBLE,
    num_df DOUBLE,
    den_df DOUBLE,
    p_value DOUBLE,
    emm_json JSON,
    pairwise_json JSON,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
