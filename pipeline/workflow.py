"""Durable, server-enforced approval state machine for the local workbench."""
import hashlib
import io
import json
import math
from pathlib import Path
from uuid import uuid4
import zipfile
from copy import deepcopy
import polars as pl
from pipeline.storage import Store
from pipeline import engine
from pipeline.reporting import P_VALUE_POLICY, format_p_value, table_csv

GATES = {1: "data_review", 2: "plan_review", 3: "model_review", 4: "results_review"}
ACTIVE = {"screening_queued", "screening_running", "final_queued", "final_running", "refit_queued", "refit_running"}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def file_digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def selected_model(result, stage):
    return next((m for m in result.get("models", []) if m.get("selected") and m.get("stage") == stage), None)


def with_selection(result, family):
    """Preview a choice without modifying the immutable screening recommendation."""
    chosen = deepcopy(result)
    if result.get("schema_version") == 3 and not any(m.get("candidate_id") == family for m in result.get("models", [])):
        raise ValueError("Protocol 3 requires an exact candidate ID, not a family-only selection.")
    if not any(m.get("stage") == "screening" and (m.get("candidate_id") == family or m.get("family") == family) for m in chosen.get("models", [])):
        raise ValueError("The requested model was not fitted in this revision.")
    for model in chosen["models"]:
        if model.get("stage") == "screening":
            model["selected"] = (model.get("candidate_id") == family or model["family"] == family)
    model = selected_model(chosen, "screening")
    chosen["selected_family"] = model["family"]
    chosen["selected_candidate_id"] = model.get("candidate_id")
    return chosen


def eligible_families(result):
    return [m.get("candidate_id", m["family"]) for m in result.get("models", []) if m.get("stage") == "screening"
            and not assessment(with_selection(result, m.get("candidate_id", m["family"])), "screening")[0]]


def plot_names(result, model):
    keys = ["residual_plot"]
    if result.get("protocol_version"):
        keys.append("check_model_plot")
        if model["family"] == "Gaussian_LMM":
            keys.extend(["qq_plot", "fitted_plot"])
    return [model.get("diagnostics", {}).get(k) for k in keys]


def assessment(result, stage):
    """Return hard blocks and reviewable warnings separately."""
    hard, warnings = [], []
    model = selected_model(result or {}, stage)
    if not model:
        return ["No selected eligible model is available."], []
    if model.get("status") != "ok" or model.get("converged") is not True or model.get("hessian_positive_definite") is not True:
        hard.append("The selected model failed numerical validity checks.")
    aic = model.get("aic")
    if not isinstance(aic, (float, int)) or not math.isfinite(aic):
        hard.append("A finite AIC is required.")
    d = model.get("diagnostics", {})
    for k in ("uniformity_p_value", "dispersion_p_value", "outliers_p_value"):
        value = d.get(k)
        if not isinstance(value, (float, int)) or not math.isfinite(value) or not 0 <= value <= 1:
            hard.append(f"Missing or invalid diagnostic: {k}.")
        elif value < .05:
            label = format_p_value(value)
            comparison = label if label.startswith("<") else f"= {label}"
            warnings.append(f"{k.replace('_', ' ')} {comparison} is below 0.05.")
    if d.get("error") or not d.get("residual_plot"):
        hard.append("Complete residual diagnostics and a plot are required.")
    if result.get("protocol_version"):
        if d.get("visual_error") or not all(plot_names(result, model)):
            hard.append("Complete protocol diagnostic plots are required.")
        if not model.get("summary_text"):
            hard.append("The fitted model summary is missing.")
    if result.get("schema_version") == 3 and model.get("section_refit_eligible"):
        hard.append("Section variance collapsed. Explicitly refit without Section and review the alternative.")
    if model.get("boundary_checks") and not model["boundary_checks"].get("acceptable"):
        warnings.append("Gaussian boundary checks are not adequate for the bounded outcome.")
    if model.get("singular_fit_warning"):
        warnings.append("The selected fit is singular; review the random effect.")
    fit_warnings = model.get("warnings", [])
    warnings.extend([fit_warnings] if isinstance(fit_warnings, str) else fit_warnings)
    if stage == "final":
        required = ("anova", "emmeans", "pairwise") if result.get("schema_version") != 3 or len(result.get("condition_levels", [])) > 2 else ("anova", "emmeans")
        if result.get("status") != "completed" or not all(result.get(k) for k in required):
            hard.append("Final inference is incomplete.")
        else:
            if result.get("schema_version") == 3:
                primary = result.get("primary_test", {})
                if not primary.get("method") or primary != result.get("omnibus", [None])[0] or primary != result["anova"][0]:
                    hard.append("Primary omnibus inference and its compatibility alias must agree.")
                for record in result["emmeans"]:
                    if not isinstance(record.get("SE"), (int, float)) or not math.isfinite(record["SE"]) or record["SE"] < 0:
                        hard.append("Invalid EMM standard error.")
                levels = result.get("condition_levels", [])
                if len(levels) > 2:
                    expected = {frozenset((a,b)) for i,a in enumerate(levels) for b in levels[i+1:]}
                    pairs = result.get("pairwise", [])
                    actual = [frozenset((p.get("group1"),p.get("group2"))) for p in pairs]
                    if len(actual) != len(expected) or set(actual) != expected or any(p.get("adjustment") != "tukey" for p in pairs):
                        hard.append("All Tukey-adjusted pairwise contrasts are required.")
            for table, alternatives in (("anova", ("statistic",)), ("emmeans", ("estimate", "emmean", "response", "rate", "prob")), ("pairwise", ("estimate", "ratio", "odds.ratio"))):
                for record in result.get(table, []):
                    estimate = next((record[k] for k in alternatives if k in record), None)
                    if not isinstance(estimate, (float, int)) or not math.isfinite(estimate):
                        hard.append(f"Non-estimable or invalid {table} results.")
                        break
                    if table != "emmeans":
                        p = record.get("p_value" if table == "anova" else "p.value")
                        if not isinstance(p, (float, int)) or not math.isfinite(p) or not 0 <= p <= 1:
                            hard.append(f"Invalid {table} inference p-value.")
                            break
    return hard, warnings


class Workflow(Store):
    def _event(self, con, run_id, event, detail, attempt=None):
        con.execute("INSERT INTO workflow_events(event_id,run_id,attempt_id,event,detail) VALUES (?,?,?,?,?)",
                    [str(uuid4()), run_id, attempt, event, detail])

    def _row(self, con, run_id):
        cursor = con.execute("SELECT r.*, u.filename FROM workflow_runs r JOIN stg_uploads u USING(upload_id) WHERE r.run_id=?", [run_id])
        values = cursor.fetchone()
        if not values:
            raise ValueError("Analysis revision not found.")
        row = dict(zip([c[0] for c in cursor.description], values))
        choice = con.execute("SELECT approved_family,approved_candidate_id FROM workflow_model_choices WHERE run_id=?", [run_id]).fetchone()
        row["approved_family"] = choice[0] if choice else None
        row["approved_candidate_id"] = choice[1] if choice else None
        for field in ("config", "screening", "final_result", "pending_operation"):
            if row[field] is not None:
                row[field] = json.loads(row[field])
        if row["screening"]:
            for (batch,) in con.execute("SELECT result FROM workflow_candidate_batches WHERE run_id=? ORDER BY created_at", [run_id]).fetchall():
                extra = json.loads(batch)
                row["screening"]["models"].extend(extra["models"])
                if extra.get("selected_candidate_id") and row["screening"].get("selected_candidate_id") not in eligible_families(row["screening"]):
                    row["screening"].update({k: extra[k] for k in ("selected_candidate_id", "selected_family", "recommended_candidate_id", "recommended_family", "recommendation_reason") if k in extra})
        return row

    def get(self, run_id):
        with self.connect() as con:
            return self._row(con, run_id)

    def list_runs(self):
        with self.connect() as con:
            return con.execute("SELECT r.run_id,u.filename,r.status,r.parent_id,r.created_at FROM workflow_runs r JOIN stg_uploads u USING(upload_id) ORDER BY r.created_at DESC LIMIT 100").pl()

    def records(self, table, run_id):
        if table not in {"workflow_events", "workflow_approvals", "workflow_attempts", "workflow_artifacts"}:
            raise ValueError("Unsupported record type.")
        with self.connect() as con:
            cur = con.execute(f"SELECT * FROM {table} WHERE run_id=?", [run_id])
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]

    def create(self, content, filename, raw, prepared, config, parent_id=None):
        config = dict(config)
        if prepared.profile.get("schema_version") != 3:
            raise ValueError("New analyses require the protocol 3 Section/FOV layout.")
        config.update(schema_version=3, protocol_version="rg-3", scale=prepared.profile["scale"])
        kind = prepared.profile["outcome_type"]
        config["formula"] = ("cbind(Successes, Trials - Successes)" if kind == "binomial_counts" else "Response") + " ~ Condition + (1 | Animal/Section)"
        config["candidate_families"] = {"continuous": ["Gaussian_LMM"] + (["Gamma_GLMM"] if prepared.profile["strictly_positive"] else []),
            "discrete": ["Poisson_GLMM", "NegBinomial_GLMM"],
            "bounded": ["Gaussian_LMM", "OrderedBeta_GLMM" if ((prepared.frame["ModelResponse"] == 0) | (prepared.frame["ModelResponse"] == 1)).any() else "Beta_GLMM"],
            "binomial_counts": ["BetaBinomial_GLMM"]}[kind]
        config.setdefault("bootstrap", False)
        config.setdefault("bootstrap_replicates", 500)
        config.setdefault("bootstrap_timeout", 7200)
        if not 500 <= config["bootstrap_replicates"] <= 10000 or not 10 <= config["bootstrap_timeout"] <= 86400:
            raise ValueError("Invalid bootstrap replicate count or timeout.")
        for key, default in (("simulations", 500), ("seed", 42), ("timeout", 600), ("additive", False)):
            config.setdefault(key, default)
        if not 250 <= config["simulations"] <= 10000 or not 0 <= config["seed"] <= 2147483647 or not 10 <= config["timeout"] <= 7200:
            raise ValueError("Invalid simulation, seed, or timeout setting.")
        config.update(profile=prepared.profile, warnings=prepared.warnings,
                      outcome_type=prepared.profile["outcome_type"])
        data_hash = digest({"file": hashlib.sha256(content).hexdigest(),
                            "mapping": {k: config.get(k) for k in ("subject", "treatment", "response", "section", "fov", "successes", "trials", "scale", "condition_labels", "condition_order", "outcome", "missing")}})
        engine_hash = engine.engine_identity()
        revision = digest({"data": data_hash, "config": config, "engine": engine_hash})
        uid = self.save_upload(content, filename, raw, prepared, config)
        run_id = str(uuid4())
        # Store a content checksum so an altered Parquet snapshot cannot reuse approval.
        config["processed_sha256"] = file_digest(self.directory / "uploads" / uid / "processed.parquet")
        config["exclusions_sha256"] = file_digest(self.directory / "uploads" / uid / "exclusions.json")
        config["raw_sha256"] = file_digest(self.directory / "uploads" / uid / "raw.parquet")
        config["original_sha256"] = hashlib.sha256(content).hexdigest()
        revision = digest({"revision": revision, "processed": config["processed_sha256"]})
        with self.connect() as con:
            con.execute("BEGIN")
            try:
                previous = self._row(con, parent_id) if parent_id else None
                carried = None
                if previous:
                    if previous["status"] == "superseded":
                        raise ValueError("This revision has already been superseded. Open the latest revision.")
                    if previous["data_hash"] == data_hash and previous["engine_hash"] == engine_hash:
                        carried = con.execute("SELECT reviewer,rationale FROM workflow_approvals WHERE run_id=? AND gate=1", [parent_id]).fetchone()
                    con.execute("UPDATE workflow_runs SET status='superseded',updated_at=CURRENT_TIMESTAMP WHERE run_id=?", [parent_id])
                    con.execute("UPDATE analysis_jobs SET status='superseded' WHERE job_id=?", [parent_id])
                    self._event(con, parent_id, "superseded", f"Replaced by revision {run_id}; downstream approvals cannot be reused.")
                con.execute("INSERT INTO analysis_jobs(job_id,upload_id,status) VALUES (?,?,?)", [run_id, uid, "plan_review" if carried else "data_review"])
                con.execute("INSERT INTO workflow_runs(run_id,upload_id,parent_id,revision_hash,data_hash,engine_hash,config,status) VALUES (?,?,?,?,?,?,?,?)",
                            [run_id, uid, parent_id, revision, data_hash, engine_hash, json.dumps(config), "plan_review" if carried else "data_review"])
                self._event(con, run_id, "created", "Immutable data and configuration snapshot saved.")
                if carried:
                    con.execute("INSERT INTO workflow_approvals(approval_id,run_id,gate,revision_hash,reviewer,rationale) VALUES (?,?,?,?,?,?)",
                                [str(uuid4()), run_id, 1, revision, carried[0], f"Carried from {parent_id}: identical data and mapping. {carried[1]}"])
                    self._event(con, run_id, "data_approval_carried", "Only data approval retained; model-plan and later approvals reset.")
                con.execute("COMMIT")
            except Exception:
                con.execute("ROLLBACK")
                raise
        return run_id

    def _fresh(self, row, expected_hash, require_engine=True):
        if row["revision_hash"] != expected_hash:
            raise ValueError("Stale approval request. Reload this revision.")
        if require_engine and row["engine_hash"] != engine.engine_identity():
            raise ValueError("The analysis engine changed. Create a new revision before proceeding.")
        for name, field in (("processed.parquet", "processed_sha256"), ("raw.parquet", "raw_sha256"), ("original.bin", "original_sha256"), ("exclusions.json", "exclusions_sha256")):
            path = self.directory / "uploads" / row["upload_id"] / name
            if field not in row["config"] and name == "exclusions.json":
                continue
            if file_digest(path) != row["config"][field]:
                raise ValueError(f"The data snapshot changed ({name}). Create a new validated revision.")

    def approve(self, run_id, gate, expected_hash, reviewer="", rationale="", selected_family=None, selected_candidate_id=None):
        # Keep legacy metadata fields readable; new UI transitions need only Proceed.
        reviewer, rationale = reviewer.strip(), rationale.strip()
        if len(reviewer) > 120 or len(rationale) > 4000:
            raise ValueError("Decision metadata exceeds the allowed length.")
        with self.connect() as con:
            con.execute("BEGIN")
            try:
                row = self._row(con, run_id)
                self._fresh(row, expected_hash)
                if row["status"] != GATES.get(gate):
                    raise ValueError("This approval gate is locked or has already been completed.")
                prior = {r[0] for r in con.execute("SELECT gate FROM workflow_approvals WHERE run_id=? AND revision_hash=?", [run_id, expected_hash]).fetchall()}
                if prior != set(range(1, gate)):
                    raise ValueError("Earlier approval gates must be completed first.")
                warnings = []
                choice = None
                if (selected_family is not None or selected_candidate_id is not None) and gate != 3:
                    raise ValueError("Model selection is only accepted at Gate 3.")
                if gate == 1:
                    profile = row["config"]["profile"]
                    warnings = (["Rows were excluded from the analysis."] if profile["dropped_rows"] else [])
                    if profile["subjects"] < 5:
                        warnings.append("Fewer than five subjects.")
                if gate == 2 and not engine.runtime_info()["available"]:
                    raise ValueError(engine.runtime_info()["error"])
                if gate in (3, 4):
                    evidence = row["screening"] if gate == 3 else row["final_result"]
                    if gate == 3:
                        choice = selected_candidate_id or selected_family or evidence.get("selected_candidate_id") or evidence["selected_family"]
                        evidence = with_selection(evidence, choice)
                    hard, warnings = assessment(evidence, "screening" if gate == 3 else "final")
                    if hard:
                        raise ValueError(" ".join(hard))
                    self._verify_artifacts(con, run_id)
                    model = selected_model(evidence, "screening" if gate == 3 else "final")
                    saved_names = {Path(p[0]).name for p in con.execute("SELECT path FROM workflow_artifacts WHERE run_id=?", [run_id]).fetchall()}
                    if any(name not in saved_names for name in plot_names(evidence, model)):
                        raise ValueError("Required diagnostic evidence is missing for the chosen model.")
                    if gate == 3:
                        con.execute("INSERT INTO workflow_model_choices(run_id,approved_family,recommended_family,approved_candidate_id) VALUES (?,?,?,?)",
                                    [run_id, model["family"], row["screening"].get("recommended_family", row["screening"].get("selected_family", model["family"])), model.get("candidate_id")])
                        self._event(con, run_id, "model_selected", f"Recommended {row['screening'].get('recommended_family', row['screening'].get('selected_family'))}; approved {choice}.")
                if gate == 4 and row["provisional"]:
                    warnings.append("Earlier diagnostic limitations remain attached to the result.")
                detail = "Proceed selected." + (" Warnings retained: " + " ".join(warnings) if warnings else "")
                if choice:
                    detail += f" Model approved: {choice}."
                next_status = {1: "plan_review", 2: "screening_queued", 3: "final_queued", 4: "approved"}[gate]
                con.execute("INSERT INTO workflow_approvals(approval_id,run_id,gate,revision_hash,reviewer,rationale) VALUES (?,?,?,?,?,?)",
                            [str(uuid4()), run_id, gate, expected_hash, reviewer, rationale or detail])
                con.execute("UPDATE workflow_runs SET status=?,provisional=?,error=NULL,updated_at=CURRENT_TIMESTAMP WHERE run_id=?",
                            [next_status, bool(row["provisional"] or (gate >= 3 and warnings)), run_id])
                con.execute("UPDATE analysis_jobs SET status=? WHERE job_id=?", [next_status, run_id])
                self._event(con, run_id, "proceeded", f"Gate {gate}: {detail}")
                con.execute("COMMIT")
            except Exception:
                con.execute("ROLLBACK")
                raise

    def request_refit(self, run_id, candidate_id, expected_hash):
        with self.connect() as con:
            row = self._row(con, run_id)
            self._fresh(row, expected_hash)
            gates = {r[0] for r in con.execute("SELECT gate FROM workflow_approvals WHERE run_id=?", [run_id]).fetchall()}
            if row["status"] not in {"model_review", "blocked"} or gates != {1, 2}:
                raise ValueError("Refitting requires the current candidate-review boundary.")
            model = next((m for m in (row["screening"] or {}).get("models", []) if m.get("candidate_id") == candidate_id), None)
            if not model or not model.get("section_refit_eligible") or model.get("random_structure") != "nested":
                raise ValueError("This candidate is not eligible for a section refit.")
            self._verify_artifacts(con, run_id)
            operation = dict(kind="refit", candidate_id=candidate_id, reason=model.get("section_refit_reason"))
            con.execute("UPDATE workflow_runs SET status='refit_queued',pending_operation=?,error=NULL WHERE run_id=?", [json.dumps(operation), run_id])
            con.execute("UPDATE analysis_jobs SET status='refit_queued' WHERE job_id=?", [run_id])
            self._event(con, run_id, "section_refit_requested", json.dumps(operation))

    def cancel(self, run_id):
        with self.connect() as con:
            row = self._row(con, run_id)
            if row["status"] not in ACTIVE:
                raise ValueError("Only queued or running stages can be cancelled.")
            operation = row.get("pending_operation") or {"kind": "screen" if row["status"].startswith("screening") else "final"}
            con.execute("UPDATE workflow_runs SET status='cancelled',pending_operation=?,updated_at=CURRENT_TIMESTAMP WHERE run_id=?", [json.dumps(operation), run_id])
            con.execute("UPDATE analysis_jobs SET status='cancelled' WHERE job_id=?", [run_id])
            self._event(con, run_id, "cancel_requested", "Cancellation requested; the active R process will be terminated.")

    def retry(self, run_id, expected_hash):
        with self.connect() as con:
            row = self._row(con, run_id)
            self._fresh(row, expected_hash)
            if row["status"] not in {"failed", "cancelled", "interrupted"}:
                raise ValueError("Only failed, cancelled, or interrupted execution can be retried. Revise blocked models.")
            gates = {x[0] for x in con.execute("SELECT gate FROM workflow_approvals WHERE run_id=?", [run_id]).fetchall()}
            recorded = con.execute("SELECT stage FROM workflow_attempts WHERE run_id=? ORDER BY started_at DESC LIMIT 1", [run_id]).fetchone()
            kind = (row.get("pending_operation") or {}).get("kind") or (recorded[0] if recorded else "final" if 3 in gates else "screen")
            next_status = {"refit": "refit_queued", "final": "final_queued", "screen": "screening_queued"}[kind]
            if 2 not in gates:
                raise ValueError("Approve the model plan first.")
            if row["active_attempt"]:
                active = con.execute("SELECT status FROM workflow_attempts WHERE attempt_id=?", [row["active_attempt"]]).fetchone()
                if active and active[0] == "running":
                    raise ValueError("Wait for the active process to stop before retrying.")
            con.execute("UPDATE workflow_runs SET status=?,error=NULL,active_attempt=NULL,updated_at=CURRENT_TIMESTAMP WHERE run_id=?", [next_status, run_id])
            con.execute("UPDATE analysis_jobs SET status=?,error=NULL WHERE job_id=?", [next_status, run_id])
            self._event(con, run_id, "retry_queued", "A new attempt will start from the last approved boundary.")

    def recover(self):
        """Only call after obtaining the exclusive worker lifetime lock."""
        with self.connect() as con:
            ids = con.execute("SELECT run_id FROM workflow_runs WHERE status IN ('screening_running','final_running','refit_running')").fetchall()
            for (run_id,) in ids:
                con.execute("UPDATE workflow_runs SET status='interrupted',error='Worker restarted; retry this stage.',updated_at=CURRENT_TIMESTAMP WHERE run_id=?", [run_id])
                con.execute("UPDATE analysis_jobs SET status='interrupted' WHERE job_id=?", [run_id])
                self._event(con, run_id, "interrupted", "Worker restarted. No approval was inferred; retry requires an explicit action.")
            con.execute("UPDATE workflow_attempts SET status='interrupted',finished_at=CURRENT_TIMESTAMP WHERE status='running'")

    def claim(self):
        with self.connect() as con:
            match = con.execute("SELECT run_id FROM workflow_runs WHERE status IN ('screening_queued','final_queued','refit_queued') ORDER BY created_at LIMIT 1").fetchone()
            if not match:
                return None
            row = self._row(con, match[0])
            try:
                self._fresh(row, row["revision_hash"])
            except (ValueError, OSError) as exc:
                con.execute("UPDATE workflow_runs SET status='blocked',error=?,updated_at=CURRENT_TIMESTAMP WHERE run_id=?", [str(exc), row["run_id"]])
                con.execute("UPDATE analysis_jobs SET status='blocked',error=? WHERE job_id=?", [str(exc), row["run_id"]])
                self._event(con, row["run_id"], "blocked", str(exc))
                return None
            stage = "screen" if row["status"] == "screening_queued" else "refit" if row["status"] == "refit_queued" else "final"
            attempt = str(uuid4())
            directory = self.directory / "runs" / row["run_id"] / attempt
            directory.mkdir(parents=True)
            con.execute("BEGIN")
            try:
                con.execute("INSERT INTO workflow_attempts(attempt_id,run_id,stage,status,directory) VALUES (?,?,?,'running',?)", [attempt, row["run_id"], stage, str(directory.relative_to(self.directory))])
                con.execute("UPDATE workflow_runs SET status=?,active_attempt=?,updated_at=CURRENT_TIMESTAMP WHERE run_id=?", ["screening_running" if stage == "screen" else "refit_running" if stage == "refit" else "final_running", attempt, row["run_id"]])
                con.execute("UPDATE analysis_jobs SET status='running' WHERE job_id=?", [row["run_id"]])
                self._event(con, row["run_id"], "stage_started", "Candidate screening" if stage == "screen" else "Final fit and inference", attempt)
                con.execute("COMMIT")
                return row, attempt, stage, directory
            except Exception:
                con.execute("ROLLBACK")
                raise

    def heartbeat(self, run_id, attempt):
        with self.connect() as con:
            row = con.execute("SELECT status, active_attempt FROM workflow_runs WHERE run_id=?", [run_id]).fetchone()
            if not row:
                return True
            con.execute("UPDATE workflow_attempts SET heartbeat_at=CURRENT_TIMESTAMP WHERE attempt_id=? AND status='running'", [attempt])
            return row[0] not in {"screening_running", "final_running", "refit_running"} or row[1] != attempt

    def event(self, run_id, attempt, event, detail):
        with self.connect() as con:
            self._event(con, run_id, event, detail, attempt)

    def _verify_artifacts(self, con, run_id):
        artifacts = con.execute("SELECT path,sha256 FROM workflow_artifacts WHERE run_id=?", [run_id]).fetchall()
        if not artifacts:
            raise ValueError("No persisted evidence is available.")
        for name, sha in artifacts:
            path = self.directory / name
            if not path.is_file() or file_digest(path) != sha:
                raise ValueError(f"Evidence changed or is missing: {Path(name).name}. Create a new revision.")

    def checkpoint(self, run_id, candidate_id=None):
        with self.connect() as con:
            self._verify_artifacts(con, run_id)
            if candidate_id:
                saved = con.execute("SELECT checkpoint_path,checkpoint_sha256 FROM workflow_candidates WHERE run_id=? AND candidate_id=?", [run_id, candidate_id]).fetchone()
                if not saved or file_digest(self.directory / saved[0]) != saved[1]:
                    raise ValueError("Exact candidate checkpoint is missing or changed.")
                return str(self.directory / saved[0])
            cur = con.execute("SELECT a.path FROM workflow_artifacts a JOIN workflow_attempts t USING(attempt_id) WHERE a.run_id=? AND t.stage='screen' AND t.status='completed' AND a.path LIKE '%/checkpoint.rds' ORDER BY t.started_at DESC LIMIT 1", [run_id]).fetchone()
            if not cur:
                raise ValueError("No valid candidate checkpoint is available.")
            return str(self.directory / cur[0])

    def finish(self, run_id, attempt, stage, result, directory):
        with self.connect() as con:
            con.execute("BEGIN")
            try:
                row = self._row(con, run_id)
                if row["status"] not in {"screening_running", "final_running", "refit_running"} or row["active_attempt"] != attempt:
                    con.execute("UPDATE workflow_attempts SET status='cancelled',finished_at=CURRENT_TIMESTAMP WHERE attempt_id=?", [attempt])
                    con.execute("COMMIT")
                    return
                self._fresh(row, row["revision_hash"])
                for path in directory.iterdir():
                    if path.is_file():
                        con.execute("INSERT INTO workflow_artifacts VALUES (?,?,?,?,?,?)", [str(uuid4()), run_id, attempt, str(path.relative_to(self.directory)), file_digest(path), path.stat().st_size])
                for model in result.get("models", []):
                    if stage in {"screen", "refit"} or model.get("family") == "Gaussian_LMM":
                        model["evidence_attempt_id"] = attempt
                    elif model.get("candidate_id"):
                        model["evidence_attempt_id"] = model["candidate_id"].split(":")[0]
                hard, warnings = assessment(result, "screening" if stage in {"screen", "refit"} else "final")
                chosen = selected_model(result, "screening" if stage in {"screen", "refit"} else "final")
                if stage == "final" and row.get("approved_family") and result.get("selected_family") != row["approved_family"]:
                    hard.append("Final inference does not match the approved model.")
                if stage == "final" and row.get("approved_candidate_id") and result.get("selected_candidate_id") != row["approved_candidate_id"]:
                    hard.append("Final inference does not match the exact approved candidate.")
                if chosen:
                    saved_paths = con.execute("SELECT path FROM workflow_artifacts WHERE run_id=?", [run_id]).fetchall()
                    names = {Path(p[0]).name for p in saved_paths}
                    if any(not name or name not in names for name in plot_names(result, chosen)):
                        hard.append("The selected model's diagnostic plots were not persisted.")
                if stage in {"screen", "refit"} and not (directory / "checkpoint.rds").is_file():
                    hard.append("Candidate checkpoint is missing.")
                if stage in {"screen", "refit"} and hard and eligible_families(result) and (directory / "checkpoint.rds").is_file():
                    chosen_id = eligible_families(result)[0]
                    result = with_selection(result, chosen_id)
                    hard, warnings = assessment(result, "screening")
                status = "blocked" if hard else "model_review" if stage in {"screen", "refit"} else "results_review"
                if stage == "final" and (result.get("bootstrap") or {}).get("status") == "incomplete":
                    status = "failed"
                field = "screening" if stage == "screen" else "final_result"
                models = result["models"] if stage in {"screen", "refit"} else [m for m in result["models"] if m["stage"] == "final"]
                result.setdefault("provenance", {}).update(attempt_id=attempt)
                self.record_result(con, row["upload_id"], run_id, result, models=models)
                if stage in {"screen", "refit"} and (directory / "checkpoint.rds").exists():
                    checkpoint = directory / "checkpoint.rds"
                    for model in models:
                        if model.get("candidate_id"):
                            con.execute("INSERT INTO workflow_candidates VALUES (?,?,?,?,?,?)", [model["candidate_id"], run_id, attempt, json.dumps(model), str(checkpoint.relative_to(self.directory)), file_digest(checkpoint)])
                if stage == "refit":
                    if hard and eligible_families(row.get("screening") or {}):
                        status = "model_review"
                    con.execute("INSERT INTO workflow_candidate_batches(run_id,attempt_id,result) VALUES (?,?,?)", [run_id, attempt, json.dumps(result)])
                    con.execute("UPDATE workflow_runs SET status=?,error=?,pending_operation=NULL,active_attempt=NULL,updated_at=CURRENT_TIMESTAMP WHERE run_id=?", [status, " ".join(hard) or None, run_id])
                else:
                    con.execute(f"UPDATE workflow_runs SET {field}=?,status=?,error=?,pending_operation=NULL,active_attempt=NULL,updated_at=CURRENT_TIMESTAMP WHERE run_id=?", [json.dumps(result), status, " ".join(hard) or None, run_id])
                con.execute("UPDATE analysis_jobs SET status=? WHERE job_id=?", [status, run_id])
                con.execute("UPDATE workflow_attempts SET status='completed',finished_at=CURRENT_TIMESTAMP,heartbeat_at=CURRENT_TIMESTAMP WHERE attempt_id=?", [attempt])
                self._event(con, run_id, "stage_completed", " ".join(hard) if hard else ("Review required. " + " ".join(warnings)), attempt)
                con.execute("COMMIT")
            except Exception:
                con.execute("ROLLBACK")
                raise

    def fail(self, run_id, attempt, error, cancelled=False):
        with self.connect() as con:
            row = self._row(con, run_id)
            status = "cancelled" if cancelled else "failed"
            con.execute("UPDATE workflow_attempts SET status=?,error=?,finished_at=CURRENT_TIMESTAMP WHERE attempt_id=?", [status, str(error), attempt])
            if row["status"] in {"screening_running", "final_running", "refit_running"} and row["active_attempt"] == attempt:
                con.execute("UPDATE workflow_runs SET status=?,error=?,active_attempt=NULL,updated_at=CURRENT_TIMESTAMP WHERE run_id=?", [status, str(error), run_id])
                con.execute("UPDATE analysis_jobs SET status=?,error=? WHERE job_id=?", [status, str(error), run_id])
            self._event(con, run_id, status, str(error), attempt)

    def export(self, run_id, expected_hash, figure_id=None):
        with self.connect() as con:
            row = self._row(con, run_id)
            self._fresh(row, expected_hash, require_engine=False)
            if row["status"] != "approved":
                raise ValueError("Final export requires all four approval gates.")
            approvals = con.execute("SELECT gate,reviewer,rationale,created_at FROM workflow_approvals WHERE run_id=? AND revision_hash=? ORDER BY gate", [run_id, expected_hash]).fetchall()
            if [a[0] for a in approvals] != [1, 2, 3, 4]:
                raise ValueError("Approval chain is incomplete.")
            self._verify_artifacts(con, run_id)
            artifacts = con.execute("SELECT path,sha256,byte_count FROM workflow_artifacts WHERE run_id=?", [run_id]).fetchall()
            events = con.execute("SELECT event,detail,created_at FROM workflow_events WHERE run_id=? ORDER BY created_at", [run_id]).fetchall()
            payload = io.BytesIO()
            with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED) as bundle:
                manifest = dict(run_id=run_id, revision_hash=expected_hash, provisional=row["provisional"],
                                config=row["config"], approvals=approvals, events=events, artifacts=artifacts,
                                approved_family=row.get("approved_family"), approved_candidate_id=row.get("approved_candidate_id"), selected_figure_version=figure_id,
                                recommended_family=row["screening"].get("recommended_family", row["screening"].get("selected_family")),
                                recommendation_reason=row["screening"].get("recommendation_reason"),
                                p_value_reporting=P_VALUE_POLICY,
                                gate_action="Proceed clicks with timestamps; no identity or signature required. Legacy decision metadata is preserved.")
                bundle.writestr("manifest.json", json.dumps(manifest, indent=2, default=str))
                final = row["final_result"]
                bundle.writestr("results.json", json.dumps(final, indent=2))
                bundle.writestr("screening.json", json.dumps(row["screening"], indent=2))
                for k in ("anova", "omnibus", "emmeans", "pairwise"):
                    if not final.get(k):
                        continue
                    bundle.writestr(k + ".csv", table_csv(final[k]))
                    bundle.writestr(k + "-report.csv", table_csv(final[k], readable=True))
                profile = row["config"]["profile"]
                for key in ("subject_counts", "treatment_counts", "histogram", "animals_per_condition", "animal_condition_counts", "section_counts", "sections_per_animal"):
                    if profile.get(key):
                        bundle.writestr("data-review/" + key + ".csv", pl.from_dicts(profile[key]).write_csv())
                if profile.get("response_summary"):
                    bundle.writestr("data-review/response-summary.json", json.dumps(profile["response_summary"], indent=2))
                for evidence, stage in ((row["screening"], "screening"), (final, "final")):
                    for model in evidence.get("models", []):
                        if model.get("stage") == stage and model.get("summary_text"):
                            bundle.writestr(f"model-summaries/{stage}-{model.get('candidate_id', model['family']).replace(':', '-')}.txt", model["summary_text"])
                if final.get("methods_text"):
                    bundle.writestr("methods.txt", final["methods_text"])
                if figure_id:
                    saved = con.execute("SELECT manifest,directory FROM workflow_figures WHERE run_id=? AND figure_id=?", [run_id, figure_id]).fetchone()
                    selected = dict(manifest=json.loads(saved[0]), directory=saved[1]) if saved else None
                    if not selected or selected["manifest"]["result_sha256"] != digest(final):
                        raise ValueError("Figure version is missing or belongs to different results.")
                    folder = self.directory / selected["directory"]
                    for name, sha in selected["manifest"]["files"].items():
                        if file_digest(folder / name) != sha:
                            raise ValueError("Figure evidence changed: " + name)
                        bundle.write(folder / name, "publication/" + name)
                    bundle.writestr("publication/manifest.json", json.dumps(selected["manifest"], indent=2))
                for path, _, _ in artifacts:
                    if path.endswith((".png", ".pdf")):
                        bundle.write(self.directory / path, "diagnostics/" + str(Path(path).relative_to(Path("runs") / run_id)))
            return payload.getvalue()
