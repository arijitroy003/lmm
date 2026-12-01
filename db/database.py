"""
DuckDB database manager for the LMM/GLMM data pipeline.

Provides connection management, schema initialization, and CRUD operations
for all pipeline tables using zero-copy Apache Arrow integration.
"""

import logging
import uuid
from pathlib import Path
from typing import Optional, Any

import duckdb
import polars as pl

from db.auth import validate_username

logger = logging.getLogger(__name__)

# Default database path
DEFAULT_DB_PATH = Path(__file__).parent.parent / "data_store" / "pipeline.duckdb"
SCHEMA_PATH = Path(__file__).parent / "schema.sql"


def get_user_db_path(username: str) -> Path:
    """Return the isolated DuckDB database path for a validated username."""
    safe_user = validate_username(username)
    return Path(__file__).parent.parent / "data_store" / "users" / safe_user / "pipeline.duckdb"


class DatabaseManager:
    """Manages DuckDB connections and operations for the LMM/GLMM pipeline."""

    def __init__(self, db_path: Optional[Path] = None):
        """Initialize database manager.
        
        Args:
            db_path: Path to DuckDB database file. Uses default if None.
        """
        self.db_path = db_path or DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn: Optional[duckdb.DuckDBPyConnection] = None
        logger.info(f"DatabaseManager initialized with db_path={self.db_path}")

    def connect(self) -> duckdb.DuckDBPyConnection:
        """Get or create database connection."""
        if self._conn is None:
            self._conn = duckdb.connect(str(self.db_path))
            logger.info(f"Connected to DuckDB at {self.db_path}")
        return self._conn

    def close(self):
        """Close the database connection."""
        if self._conn is not None:
            self._conn.close()
            self._conn = None
            logger.info("Database connection closed")

    def initialize_schema(self):
        """Create all tables from schema.sql if they don't exist."""
        conn = self.connect()
        schema_sql = SCHEMA_PATH.read_text()
        conn.execute(schema_sql)
        logger.info("Database schema initialized successfully")

    @staticmethod
    def generate_id() -> str:
        """Generate a unique identifier."""
        return str(uuid.uuid4())

    # ── Upload Logging ──────────────────────────────────────────────

    def log_upload(
        self,
        filename: str,
        row_count: int,
        column_count: int,
        file_size_bytes: int,
        file_type: str,
    ) -> str:
        """Log a raw file upload event.
        
        Args:
            filename: Original filename.
            row_count: Number of rows in the dataset.
            column_count: Number of columns.
            file_size_bytes: File size in bytes.
            file_type: File extension type ('csv', 'xlsx', 'parquet').
            
        Returns:
            Generated upload_id.
        """
        conn = self.connect()
        upload_id = self.generate_id()
        conn.execute(
            """
            INSERT INTO stg_uploads (upload_id, filename, row_count, column_count, file_size_bytes, file_type)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [upload_id, filename, row_count, column_count, file_size_bytes, file_type],
        )
        logger.info(f"Logged upload: {filename} (upload_id={upload_id})")
        return upload_id

    # ── Measurement Storage ─────────────────────────────────────────

    def store_measurements(
        self,
        upload_id: str,
        df: pl.DataFrame,
        subject_col: str,
        treatment_col: str,
        response_col: str,
        outcome_type: str,
    ) -> int:
        """Store cleaned measurements from a Polars DataFrame.
        
        Uses Arrow zero-copy transfer for efficiency.
        
        Args:
            upload_id: Reference to the source upload.
            df: Polars DataFrame with the cleaned data.
            subject_col: Column name for subject/random effect.
            treatment_col: Column name for treatment/fixed effect.
            response_col: Column name for response variable.
            outcome_type: 'continuous' or 'discrete'.
            
        Returns:
            Number of rows inserted.
        """
        conn = self.connect()

        # Build the insert DataFrame with standardized columns
        records = df.select([
            pl.lit(None).alias("measurement_id"),  # placeholder
            pl.lit(upload_id).alias("upload_id"),
            pl.col(subject_col).cast(pl.Utf8).alias("subject_id"),
            pl.col(treatment_col).cast(pl.Utf8).alias("treatment"),
            pl.lit(response_col).alias("response_name"),
            pl.col(response_col).cast(pl.Float64).alias("response_value"),
            pl.lit(outcome_type).alias("outcome_type"),
        ]).with_columns(
            pl.Series("measurement_id", [self.generate_id() for _ in range(df.height)])
        )

        # Zero-copy Arrow transfer
        arrow_table = records.to_arrow()
        conn.execute("INSERT INTO fact_measurements SELECT * FROM arrow_table")
        logger.info(
            f"Stored {records.height} measurements for upload_id={upload_id}"
        )
        return records.height

    # ── Model Run Logging ───────────────────────────────────────────

    def log_model_run(
        self,
        upload_id: str,
        response_name: str,
        model_family: str,
        model_formula: str,
        estimation_method: str,
        aic: Optional[float] = None,
        bic: Optional[float] = None,
        log_likelihood: Optional[float] = None,
        hessian_positive_definite: Optional[bool] = None,
        singular_fit_warning: Optional[bool] = None,
        convergence_code: Optional[int] = None,
        selected_model: bool = False,
    ) -> str:
        """Log a model run with fit metadata.
        
        Returns:
            Generated model_run_id.
        """
        conn = self.connect()
        model_run_id = self.generate_id()
        conn.execute(
            """
            INSERT INTO dim_model_runs 
            (model_run_id, upload_id, response_name, model_family, model_formula, 
             estimation_method, aic, bic, log_likelihood, hessian_positive_definite, 
             singular_fit_warning, convergence_code, selected_model)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                model_run_id, upload_id, response_name, model_family, model_formula,
                estimation_method, aic, bic, log_likelihood, hessian_positive_definite,
                singular_fit_warning, convergence_code, selected_model,
            ],
        )
        logger.info(
            f"Logged model run: {model_family} (model_run_id={model_run_id}, AIC={aic})"
        )
        return model_run_id

    # ── Diagnostics Storage ─────────────────────────────────────────

    def log_diagnostics(
        self,
        model_run_id: str,
        uniformity_ks_statistic: Optional[float] = None,
        uniformity_p_value: Optional[float] = None,
        dispersion_statistic: Optional[float] = None,
        dispersion_p_value: Optional[float] = None,
        outlier_count: Optional[int] = None,
        outliers_p_value: Optional[float] = None,
        zero_inflation_p_value: Optional[float] = None,
        overall_pass: Optional[bool] = None,
    ) -> str:
        """Log DHARMa diagnostic results for a model run.
        
        Returns:
            Generated diagnostic_id.
        """
        conn = self.connect()
        diagnostic_id = self.generate_id()
        conn.execute(
            """
            INSERT INTO fact_model_diagnostics
            (diagnostic_id, model_run_id, uniformity_ks_statistic, uniformity_p_value,
             dispersion_statistic, dispersion_p_value, outlier_count, outliers_p_value,
             zero_inflation_p_value, overall_pass)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                diagnostic_id, model_run_id, uniformity_ks_statistic, uniformity_p_value,
                dispersion_statistic, dispersion_p_value, outlier_count, outliers_p_value,
                zero_inflation_p_value, overall_pass,
            ],
        )
        logger.info(
            f"Logged diagnostics for model_run_id={model_run_id} (pass={overall_pass})"
        )
        return diagnostic_id

    # ── ANOVA & EMMs Storage ────────────────────────────────────────

    def log_anova_emmeans(
        self,
        model_run_id: str,
        term: str,
        test_type: str,
        statistic_name: Optional[str] = None,
        statistic_value: Optional[float] = None,
        num_df: Optional[float] = None,
        den_df: Optional[float] = None,
        p_value: Optional[float] = None,
        emm_json: Optional[str] = None,
        pairwise_json: Optional[str] = None,
    ) -> str:
        """Log ANOVA and estimated marginal means results.
        
        Returns:
            Generated result_id.
        """
        conn = self.connect()
        result_id = self.generate_id()
        conn.execute(
            """
            INSERT INTO fact_anova_emmeans
            (result_id, model_run_id, term, test_type, statistic_name,
             statistic_value, num_df, den_df, p_value, emm_json, pairwise_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                result_id, model_run_id, term, test_type, statistic_name,
                statistic_value, num_df, den_df, p_value, emm_json, pairwise_json,
            ],
        )
        logger.info(
            f"Logged ANOVA/EMMs for model_run_id={model_run_id}, term={term}"
        )
        return result_id

    # ── Mark Selected Model ─────────────────────────────────────────

    def mark_selected_model(self, model_run_id: str):
        """Mark a model run as the selected/best model."""
        conn = self.connect()
        conn.execute(
            "UPDATE dim_model_runs SET selected_model = TRUE WHERE model_run_id = ?",
            [model_run_id],
        )
        logger.info(f"Marked model_run_id={model_run_id} as selected model")

    # ── Query Helpers ───────────────────────────────────────────────

    def _query_polars(
        self, query: str, params: Optional[list[Any]] = None
    ) -> pl.DataFrame:
        """Execute a SQL query and return results as a Polars DataFrame via Arrow."""
        conn = self.connect()
        arrow_table = conn.execute(query, params or []).to_arrow_table()
        return pl.from_arrow(arrow_table)

    def get_model_runs_for_upload(self, upload_id: str) -> pl.DataFrame:
        """Retrieve all model runs for a given upload."""
        return self._query_polars(
            "SELECT * FROM dim_model_runs WHERE upload_id = ? ORDER BY created_at",
            [upload_id],
        )

    def get_diagnostics_for_model(self, model_run_id: str) -> pl.DataFrame:
        """Retrieve diagnostics for a given model run."""
        return self._query_polars(
            "SELECT * FROM fact_model_diagnostics WHERE model_run_id = ?",
            [model_run_id],
        )

    def get_results_for_model(self, model_run_id: str) -> pl.DataFrame:
        """Retrieve ANOVA/EMMs results for a given model run."""
        return self._query_polars(
            "SELECT * FROM fact_anova_emmeans WHERE model_run_id = ?",
            [model_run_id],
        )

    def get_upload_history(self) -> pl.DataFrame:
        """Retrieve all upload records."""
        return self._query_polars(
            "SELECT * FROM stg_uploads ORDER BY uploaded_at DESC"
        )

    def get_full_pipeline_summary(self, upload_id: str) -> dict[str, Any]:
        """Get a complete pipeline summary for an upload including all model runs, diagnostics, and results."""
        conn = self.connect()
        summary = {
            "upload": conn.execute(
                "SELECT * FROM stg_uploads WHERE upload_id = ?", [upload_id]
            ).fetchdf().to_dict(orient="records"),
            "measurements_count": conn.execute(
                "SELECT COUNT(*) as n FROM fact_measurements WHERE upload_id = ?", [upload_id]
            ).fetchone()[0],
            "model_runs": conn.execute(
                """
                SELECT mr.*, md.overall_pass as diagnostics_pass, md.uniformity_p_value, md.dispersion_p_value
                FROM dim_model_runs mr
                LEFT JOIN fact_model_diagnostics md ON mr.model_run_id = md.model_run_id
                WHERE mr.upload_id = ?
                ORDER BY mr.created_at
                """, [upload_id]
            ).fetchdf().to_dict(orient="records"),
            "results": conn.execute(
                """
                SELECT ae.* FROM fact_anova_emmeans ae
                JOIN dim_model_runs mr ON ae.model_run_id = mr.model_run_id
                WHERE mr.upload_id = ? AND mr.selected_model = TRUE
                """, [upload_id]
            ).fetchdf().to_dict(orient="records"),
        }
        return summary
