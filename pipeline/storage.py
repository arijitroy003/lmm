from contextlib import contextmanager
import fcntl
import threading
import hashlib
import json
from pathlib import Path
from uuid import uuid4
import duckdb
import polars as pl

_DB_LOCK = threading.RLock()

ROOT = Path(__file__).resolve().parents[1]


class Store:
    def __init__(self, directory="data_store"):
        self.directory = Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "data.duckdb"
        with self.connect() as con:
            con.execute((ROOT / "db/schema.sql").read_text())

    @contextmanager
    def connect(self):
        # Serialize short transactions across UI threads and local CLI processes.
        with _DB_LOCK, (self.directory / ".database.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            con = duckdb.connect(str(self.path))
            try:
                yield con
            finally:
                con.close()
                fcntl.flock(lock, fcntl.LOCK_UN)

    def save_upload(self, content, filename, raw, prepared, configuration):
        uid = str(uuid4())
        destination = self.directory / "uploads" / uid
        destination.mkdir(parents=True)
        raw_path = destination / "original.bin"
        raw_path.write_bytes(content)
        raw.write_parquet(destination / "raw.parquet")
        prepared.frame.write_parquet(destination / "processed.parquet")
        (destination / "exclusions.json").write_text(json.dumps(prepared.exclusions, indent=2))
        frame = prepared.frame.select(
            pl.Series("measurement_id", [str(uuid4()) for _ in range(prepared.frame.height)]),
            pl.lit(uid).alias("upload_id"), pl.col("Mouse").cast(pl.String).alias("mouse_id"),
            pl.col("TX").cast(pl.String).alias("treatment"),
            pl.lit(prepared.profile["response_name"]).alias("response_name"),
            pl.col("Response").alias("response_value"),
            pl.lit(prepared.profile["outcome_type"]).alias("outcome_type"),
            *[(pl.col(source) if source in prepared.frame.columns else pl.lit(None)).alias(target)
              for source,target in (("Section","section_id"),("FOV","fov_id"),("SourceRow","source_row"),("Successes","successes"),("Trials","trials"))])
        with self.connect() as con:
            con.execute("BEGIN")
            try:
                con.execute("INSERT INTO stg_uploads(upload_id,filename,row_count,column_count,raw_path,sha256,configuration) VALUES (?,?,?,?,?,?,?)",
                            [uid, filename, raw.height, raw.width, str(raw_path), hashlib.sha256(content).hexdigest(), json.dumps(configuration)])
                con.register("observations", frame.to_arrow())
                con.execute("INSERT INTO fact_measurements (measurement_id,upload_id,mouse_id,treatment,response_name,response_value,outcome_type,section_id,fov_id,source_row,successes,trials) SELECT * FROM observations")
                con.execute("COMMIT")
            except Exception:
                con.execute("ROLLBACK")
                raise
        return uid

    def start_job(self, upload_id):
        jid = str(uuid4())
        with self.connect() as con:
            con.execute("INSERT INTO analysis_jobs(job_id,upload_id,status) VALUES (?,?,'running')", [jid, upload_id])
        return jid

    def fail_job(self, job_id, error):
        with self.connect() as con:
            con.execute("UPDATE analysis_jobs SET status='failed',error=? WHERE job_id=?", [str(error), job_id])

    def save_result(self, upload_id, job_id, result):
        with self.connect() as con:
            con.execute("BEGIN")
            try:
                self.record_result(con, upload_id, job_id, result)
                con.execute("COMMIT")
            except Exception:
                con.execute("ROLLBACK")
                raise

    def history(self, legacy_only=False):
        with self.connect() as con:
            where = " WHERE NOT EXISTS (SELECT 1 FROM workflow_runs w WHERE w.run_id=j.job_id)" if legacy_only else ""
            return con.execute("SELECT j.job_id,u.filename,j.status,j.created_at,j.error FROM analysis_jobs j JOIN stg_uploads u USING(upload_id)" + where + " ORDER BY j.created_at DESC LIMIT 50").pl()

    def record_result(self, con, upload_id, job_id, result, models=None):
        for model in (result["models"] if models is None else models):
            mid = str(uuid4())
            con.execute("INSERT INTO dim_model_runs(model_run_id,upload_id,model_family,estimation_method,stage,selected,status,aic,bic,log_likelihood,hessian_positive_definite,singular_fit_warning,metadata) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        [mid, upload_id, model["family"], model["estimation_method"], model["stage"], model["selected"], model["status"], model.get("aic"), model.get("bic"), model.get("log_likelihood"), model.get("hessian_positive_definite"), model.get("singular_fit_warning"), json.dumps({**model, "job_id": job_id, "provenance": result.get("provenance")})])
            d = model.get("diagnostics")
            if d:
                con.execute("INSERT INTO fact_model_diagnostics VALUES (?,?,?,?,?,?,?)", [str(uuid4()), mid, d.get("uniformity_p_value"), d.get("dispersion_p_value"), d.get("outliers_p_value"), d.get("overall_pass"), json.dumps(d)])
            if model["selected"] and model["stage"] == "final":
                for row in result.get("anova", []):
                    con.execute("INSERT INTO fact_anova_emmeans VALUES (?,?,?,?,?,?,?)", [str(uuid4()), mid, row["term"], row.get("statistic"), row.get("p_value"), json.dumps(result.get("emmeans", [])), json.dumps(result.get("pairwise", []))])
        con.execute("UPDATE analysis_jobs SET status=?,result=? WHERE job_id=?", [result.get("status", "completed"), json.dumps(result), job_id])
