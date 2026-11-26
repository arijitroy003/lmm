CREATE TABLE IF NOT EXISTS stg_uploads (
 upload_id VARCHAR PRIMARY KEY, filename VARCHAR NOT NULL,
 uploaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, row_count INTEGER NOT NULL,
 column_count INTEGER NOT NULL, raw_path VARCHAR NOT NULL, sha256 VARCHAR NOT NULL,
 configuration JSON NOT NULL
);
CREATE TABLE IF NOT EXISTS fact_measurements (
 measurement_id VARCHAR PRIMARY KEY, upload_id VARCHAR REFERENCES stg_uploads(upload_id),
 mouse_id VARCHAR NOT NULL, treatment VARCHAR NOT NULL, response_name VARCHAR NOT NULL,
 response_value DOUBLE NOT NULL, outcome_type VARCHAR NOT NULL
);
CREATE TABLE IF NOT EXISTS dim_model_runs (
 model_run_id VARCHAR PRIMARY KEY, upload_id VARCHAR REFERENCES stg_uploads(upload_id),
 model_family VARCHAR NOT NULL, estimation_method VARCHAR NOT NULL,
 stage VARCHAR NOT NULL, selected BOOLEAN NOT NULL, status VARCHAR NOT NULL,
 aic DOUBLE, bic DOUBLE, log_likelihood DOUBLE,
 hessian_positive_definite BOOLEAN, singular_fit_warning BOOLEAN,
 metadata JSON NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS fact_model_diagnostics (
 diagnostic_id VARCHAR PRIMARY KEY, model_run_id VARCHAR REFERENCES dim_model_runs(model_run_id),
 uniformity_p_value DOUBLE, dispersion_p_value DOUBLE, outliers_p_value DOUBLE,
 overall_pass BOOLEAN, details JSON NOT NULL
);
CREATE TABLE IF NOT EXISTS fact_anova_emmeans (
 result_id VARCHAR PRIMARY KEY, model_run_id VARCHAR REFERENCES dim_model_runs(model_run_id),
 term VARCHAR NOT NULL, statistic DOUBLE, p_value DOUBLE,
 emm_json JSON NOT NULL, pairwise_json JSON NOT NULL
);
CREATE TABLE IF NOT EXISTS analysis_jobs (
 job_id VARCHAR PRIMARY KEY, upload_id VARCHAR REFERENCES stg_uploads(upload_id),
 status VARCHAR NOT NULL, error VARCHAR, result JSON,
 created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Additive migration: the original upload/model tables remain intact.
CREATE TABLE IF NOT EXISTS workflow_runs (
 run_id VARCHAR PRIMARY KEY, upload_id VARCHAR NOT NULL REFERENCES stg_uploads(upload_id),
 parent_id VARCHAR, revision_hash VARCHAR NOT NULL, data_hash VARCHAR NOT NULL,
 engine_hash VARCHAR NOT NULL, config JSON NOT NULL, status VARCHAR NOT NULL,
 screening JSON, final_result JSON, active_attempt VARCHAR, error VARCHAR,
 provisional BOOLEAN DEFAULT FALSE, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
 updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS workflow_approvals (
 approval_id VARCHAR PRIMARY KEY, run_id VARCHAR NOT NULL REFERENCES workflow_runs(run_id),
 gate INTEGER NOT NULL, revision_hash VARCHAR NOT NULL, reviewer VARCHAR NOT NULL,
 rationale VARCHAR NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(run_id, gate)
);
CREATE TABLE IF NOT EXISTS workflow_attempts (
 attempt_id VARCHAR PRIMARY KEY, run_id VARCHAR NOT NULL REFERENCES workflow_runs(run_id),
 stage VARCHAR NOT NULL, status VARCHAR NOT NULL, directory VARCHAR NOT NULL,
 started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, heartbeat_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
 finished_at TIMESTAMP, error VARCHAR
);
CREATE TABLE IF NOT EXISTS workflow_events (
 event_id VARCHAR PRIMARY KEY, run_id VARCHAR NOT NULL REFERENCES workflow_runs(run_id),
 attempt_id VARCHAR, event VARCHAR NOT NULL, detail VARCHAR NOT NULL,
 created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS workflow_artifacts (
 artifact_id VARCHAR PRIMARY KEY, run_id VARCHAR NOT NULL REFERENCES workflow_runs(run_id),
 attempt_id VARCHAR NOT NULL REFERENCES workflow_attempts(attempt_id),
 path VARCHAR NOT NULL, sha256 VARCHAR NOT NULL, byte_count BIGINT NOT NULL
);

-- The screening recommendation remains immutable; Gate 3 records its own choice.
CREATE TABLE IF NOT EXISTS workflow_model_choices (
 run_id VARCHAR PRIMARY KEY REFERENCES workflow_runs(run_id),
 approved_family VARCHAR NOT NULL, recommended_family VARCHAR NOT NULL,
 created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Protocol 3 additions; historical rows and approval metadata remain intact.
ALTER TABLE fact_measurements ADD COLUMN IF NOT EXISTS section_id VARCHAR;
ALTER TABLE fact_measurements ADD COLUMN IF NOT EXISTS fov_id VARCHAR;
ALTER TABLE fact_measurements ADD COLUMN IF NOT EXISTS source_row BIGINT;
ALTER TABLE fact_measurements ADD COLUMN IF NOT EXISTS successes DOUBLE;
ALTER TABLE fact_measurements ADD COLUMN IF NOT EXISTS trials DOUBLE;
ALTER TABLE workflow_runs ADD COLUMN IF NOT EXISTS pending_operation JSON;
ALTER TABLE workflow_model_choices ADD COLUMN IF NOT EXISTS approved_candidate_id VARCHAR;
CREATE TABLE IF NOT EXISTS workflow_candidates (
 candidate_id VARCHAR PRIMARY KEY, run_id VARCHAR NOT NULL,
 attempt_id VARCHAR NOT NULL, model JSON NOT NULL,
 checkpoint_path VARCHAR NOT NULL, checkpoint_sha256 VARCHAR NOT NULL
);
CREATE TABLE IF NOT EXISTS workflow_candidate_batches (
 run_id VARCHAR NOT NULL, attempt_id VARCHAR PRIMARY KEY, result JSON NOT NULL,
 created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS workflow_figures (
 figure_id VARCHAR PRIMARY KEY, run_id VARCHAR NOT NULL, revision_hash VARCHAR NOT NULL,
 result_sha256 VARCHAR NOT NULL, settings JSON NOT NULL, manifest JSON NOT NULL,
 directory VARCHAR NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS workflow_figure_attempts (
    attempt_id VARCHAR PRIMARY KEY, run_id VARCHAR NOT NULL, status VARCHAR NOT NULL,
    settings JSON NOT NULL, error VARCHAR, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
