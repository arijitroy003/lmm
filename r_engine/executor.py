"""
R Statistical Engine Executor.

Manages the execution of R analysis scripts via subprocess,
handling data serialization, configuration, and result parsing.
"""

import json
import logging
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import polars as pl

logger = logging.getLogger(__name__)

# Path to the R analysis script
R_SCRIPT_PATH = Path(__file__).parent / "analysis.R"


@dataclass
class ModelResult:
    """Results from a single model fit."""
    family: str
    estimation_method: str
    formula: str
    aic: Optional[float] = None
    bic: Optional[float] = None
    log_likelihood: Optional[float] = None
    hessian_positive_definite: Optional[bool] = None
    singular_fit_warning: Optional[bool] = None
    convergence_code: Optional[int] = None
    selected: bool = False
    dharma: dict = field(default_factory=dict)


@dataclass
class AnalysisResult:
    """Complete analysis results from the R engine."""
    branch: str  # 'continuous' or 'discrete'
    selected_model: str
    final_estimation: str
    models: dict[str, ModelResult] = field(default_factory=dict)
    anova: Optional[dict] = None
    emmeans: Optional[Any] = None  # DataFrame-like dict
    pairwise: Optional[Any] = None  # DataFrame-like dict
    final_dharma: Optional[dict] = None
    overdispersion_detected: Optional[bool] = None
    raw_json: Optional[dict] = None
    r_stdout: str = ""
    r_stderr: str = ""


class RExecutor:
    """Executes R statistical analysis scripts via subprocess."""

    def __init__(self, r_executable: str = "Rscript"):
        """Initialize the R executor.
        
        Args:
            r_executable: Path to the Rscript executable.
        """
        self.r_executable = r_executable
        self._verify_r_installation()

    def _verify_r_installation(self):
        """Check that R and required packages are available."""
        try:
            result = subprocess.run(
                [self.r_executable, "--version"],
                capture_output=True, text=True, timeout=10,
            )
            version_line = result.stdout.split("\n")[0] if result.stdout else result.stderr.split("\n")[0]
            logger.info(f"R installation verified: {version_line}")
        except FileNotFoundError:
            logger.error(
                f"R executable not found at '{self.r_executable}'. "
                "Ensure R is installed and Rscript is on the PATH."
            )
            raise RuntimeError(
                f"Rscript not found at '{self.r_executable}'. "
                "Install R 4.3+ and ensure it's on your PATH."
            )
        except subprocess.TimeoutExpired:
            logger.warning("R version check timed out, proceeding anyway")

    def check_packages(self) -> dict[str, bool]:
        """Check which required R packages are installed.
        
        Returns:
            Dict mapping package name to installation status.
        """
        required_packages = [
            "lme4", "lmerTest", "glmmTMB", "DHARMa",
            "car", "emmeans", "performance", "jsonlite",
        ]
        check_script = (
            'pkgs <- c(' + ', '.join(f'"{p}"' for p in required_packages) + '); '
            'cat(toJSON(sapply(pkgs, requireNamespace, quietly = TRUE)))'
        )
        try:
            result = subprocess.run(
                [self.r_executable, "-e", check_script],
                capture_output=True, text=True, timeout=30,
            )
            if result.returncode == 0:
                status = json.loads(result.stdout.strip())
                return status
        except Exception as e:
            logger.warning(f"Package check failed: {e}")
        
        return {p: None for p in required_packages}

    def run_analysis(
        self,
        df: pl.DataFrame,
        treatment_var: str,
        subject_var: str,
        response_var: str,
        outcome_type: str,
        timeout: int = 300,
    ) -> AnalysisResult:
        """Execute the full R analysis pipeline.
        
        Serializes data to CSV, writes config JSON, runs the R script,
        and parses the output JSON results.
        
        Args:
            df: Preprocessed Polars DataFrame.
            treatment_var: Treatment/fixed effect column name.
            subject_var: Subject/random effect column name.
            response_var: Response variable column name.
            outcome_type: 'continuous' or 'discrete'.
            timeout: Maximum execution time in seconds.
            
        Returns:
            AnalysisResult with parsed model outputs.
            
        Raises:
            RuntimeError: If R script fails to execute.
        """
        with tempfile.TemporaryDirectory(prefix="lmm_pipeline_") as tmpdir:
            tmpdir = Path(tmpdir)

            # Write data CSV (cast categoricals to string for R compatibility)
            data_path = tmpdir / "data.csv"
            df_export = df.with_columns([
                pl.col(c).cast(pl.Utf8) for c in df.columns
                if df[c].dtype == pl.Categorical
            ])
            df_export.write_csv(data_path)
            logger.info(f"Exported {df.height} rows to {data_path}")

            # Write config JSON
            config_path = tmpdir / "config.json"
            config = {
                "treatment_var": treatment_var,
                "subject_var": subject_var,
                "response_var": response_var,
                "outcome_type": outcome_type,
            }
            config_path.write_text(json.dumps(config, indent=2))
            logger.info(f"Config written to {config_path}")

            # Output path for R results
            output_path = tmpdir / "results.json"

            # Execute R script
            cmd = [
                self.r_executable,
                str(R_SCRIPT_PATH),
                str(data_path),
                str(config_path),
                str(output_path),
            ]
            logger.info(f"Executing: {' '.join(cmd)}")

            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    cwd=str(R_SCRIPT_PATH.parent),
                )
            except subprocess.TimeoutExpired:
                raise RuntimeError(
                    f"R analysis timed out after {timeout} seconds. "
                    "Consider increasing the timeout or simplifying the model."
                )

            # Log R output
            if proc.stdout:
                logger.info(f"R stdout:\n{proc.stdout}")
            if proc.stderr:
                logger.warning(f"R stderr:\n{proc.stderr}")

            if proc.returncode != 0:
                raise RuntimeError(
                    f"R script failed (exit code {proc.returncode}).\n"
                    f"STDERR: {proc.stderr}\n"
                    f"STDOUT: {proc.stdout}"
                )

            # Parse results
            if not output_path.exists():
                raise RuntimeError(
                    "R script completed but no output file was produced.\n"
                    f"STDOUT: {proc.stdout}\n"
                    f"STDERR: {proc.stderr}"
                )

            raw_results = json.loads(output_path.read_text())
            return self._parse_results(raw_results, proc.stdout, proc.stderr)

    def _parse_results(
        self, raw: dict, stdout: str, stderr: str
    ) -> AnalysisResult:
        """Parse raw JSON results from R into structured AnalysisResult.
        
        Args:
            raw: Raw JSON dict from R script output.
            stdout: R script stdout.
            stderr: R script stderr.
            
        Returns:
            Parsed AnalysisResult.
        """
        models = {}
        for name, model_data in raw.get("models", {}).items():
            metrics = model_data.get("metrics", {})
            conv = metrics.get("convergence", {})
            models[name] = ModelResult(
                family=model_data.get("family", name),
                estimation_method=model_data.get("estimation", "ML"),
                formula=model_data.get("formula", ""),
                aic=metrics.get("aic"),
                bic=metrics.get("bic"),
                log_likelihood=metrics.get("log_likelihood"),
                hessian_positive_definite=metrics.get("hessian_pd"),
                singular_fit_warning=conv.get("singular"),
                convergence_code=conv.get("code"),
                selected=model_data.get("selected", False),
                dharma=model_data.get("dharma", {}),
            )

        result = AnalysisResult(
            branch=raw.get("branch", "unknown"),
            selected_model=raw.get("selected_model", ""),
            final_estimation=raw.get("final_estimation", ""),
            models=models,
            anova=raw.get("anova"),
            emmeans=raw.get("emmeans"),
            pairwise=raw.get("pairwise"),
            final_dharma=raw.get("final_dharma"),
            overdispersion_detected=raw.get("overdispersion_detected"),
            raw_json=raw,
            r_stdout=stdout,
            r_stderr=stderr,
        )

        logger.info(
            f"Analysis complete: branch={result.branch}, "
            f"selected={result.selected_model}, "
            f"models_fitted={list(models.keys())}"
        )
        return result
