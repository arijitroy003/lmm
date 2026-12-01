"""
High-Performance Preprocessing & Profiling Layer (Polars).

Handles data ingestion, standardization, factor coercion, distribution 
profiling, and dispersion analysis for the LMM/GLMM pipeline.
"""

import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional

import polars as pl

logger = logging.getLogger(__name__)


class OutcomeType(str, Enum):
    """Classification of response variable outcome type."""
    CONTINUOUS = "continuous"
    DISCRETE = "discrete"


@dataclass
class DistributionProfile:
    """Distribution characteristics of a response variable."""
    outcome_type: OutcomeType
    mean: float
    variance: float
    std_dev: float
    skewness: float
    kurtosis: float
    min_value: float
    max_value: float
    n_obs: int
    n_missing: int
    all_positive: bool
    is_integer_valued: bool
    # Overdispersion metrics (for count data)
    overdispersion_ratio: Optional[float] = None
    is_overdispersed: Optional[bool] = None
    # Recommended model families based on profiling
    recommended_families: list[str] = field(default_factory=list)


@dataclass
class PreprocessingResult:
    """Result container for the preprocessing pipeline."""
    df: pl.DataFrame
    subject_col: str
    treatment_col: str
    response_col: str
    outcome_type: OutcomeType
    profile: DistributionProfile
    original_columns: list[str]
    standardized_columns: dict[str, str]  # original -> standardized
    warnings: list[str] = field(default_factory=list)


def _to_snake_case(name: str) -> str:
    """Convert a column name to snake_case.
    
    Handles camelCase, PascalCase, spaces, hyphens, and other separators.
    
    Args:
        name: Original column name.
        
    Returns:
        snake_case version of the name.
    """
    # Replace common separators with underscore
    s = re.sub(r'[\s\-\.]+', '_', name.strip())
    # Insert underscore before uppercase letters in camelCase/PascalCase
    s = re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', s)
    s = re.sub(r'([A-Z]+)([A-Z][a-z])', r'\1_\2', s)
    # Lowercase and clean up multiple underscores
    s = re.sub(r'_+', '_', s.lower())
    return s.strip('_')


class PreprocessingPipeline:
    """
    Multi-threaded Polars preprocessing pipeline for experimental datasets.
    
    Handles:
    - File ingestion (CSV, Excel, Parquet)
    - Column name standardization (snake_case)
    - Factor coercion for categorical variables
    - Distribution profiling and skewness analysis
    - Overdispersion detection for count data
    - Model family recommendation
    """

    # Overdispersion threshold: variance/mean ratio above this suggests NegBin
    OVERDISPERSION_THRESHOLD = 1.25

    def __init__(self):
        """Initialize the preprocessing pipeline."""
        self._warnings: list[str] = []

    def _add_warning(self, msg: str):
        """Add a warning message to the pipeline log."""
        self._warnings.append(msg)
        logger.warning(msg)

    # ── File Ingestion ──────────────────────────────────────────────

    def read_file(self, file_path: Path) -> pl.DataFrame:
        """Read a data file into a Polars DataFrame.
        
        Supports CSV, Excel (.xlsx/.xls), and Parquet formats.
        
        Args:
            file_path: Path to the data file.
            
        Returns:
            Raw Polars DataFrame.
            
        Raises:
            ValueError: If file type is unsupported.
            FileNotFoundError: If file does not exist.
        """
        file_path = Path(file_path)
        if not file_path.exists():
            raise FileNotFoundError(f"Data file not found: {file_path}")

        suffix = file_path.suffix.lower()
        logger.info(f"Reading file: {file_path} (type={suffix})")

        if suffix == ".csv":
            df = pl.read_csv(file_path, infer_schema_length=10000)
        elif suffix in (".xlsx", ".xls"):
            df = pl.read_excel(file_path)
        elif suffix == ".parquet":
            df = pl.read_parquet(file_path)
        else:
            raise ValueError(
                f"Unsupported file type: {suffix}. "
                "Supported formats: .csv, .xlsx, .xls, .parquet"
            )

        logger.info(f"Loaded DataFrame: {df.height} rows × {df.width} columns")
        return df

    def read_file_from_bytes(
        self, data: bytes, filename: str
    ) -> pl.DataFrame:
        """Read a data file from raw bytes (for Streamlit uploads).
        
        Args:
            data: Raw file bytes.
            filename: Original filename (used to detect format).
            
        Returns:
            Raw Polars DataFrame.
        """
        import io

        suffix = Path(filename).suffix.lower()
        logger.info(f"Reading uploaded file: {filename} (type={suffix})")

        if suffix == ".csv":
            df = pl.read_csv(io.BytesIO(data), infer_schema_length=10000)
        elif suffix in (".xlsx", ".xls"):
            df = pl.read_excel(io.BytesIO(data))
        elif suffix == ".parquet":
            df = pl.read_parquet(io.BytesIO(data))
        else:
            raise ValueError(
                f"Unsupported file type: {suffix}. "
                "Supported formats: .csv, .xlsx, .xls, .parquet"
            )

        logger.info(f"Loaded DataFrame: {df.height} rows × {df.width} columns")
        return df

    # ── Column Standardization ──────────────────────────────────────

    def standardize_columns(self, df: pl.DataFrame) -> tuple[pl.DataFrame, dict[str, str]]:
        """Standardize all column names to snake_case.
        
        Args:
            df: Input DataFrame.
            
        Returns:
            Tuple of (renamed DataFrame, mapping of original -> new names).
        """
        column_map = {}
        new_names = {}

        for col in df.columns:
            new_name = _to_snake_case(col)
            # Handle duplicate names after standardization
            if new_name in new_names.values():
                counter = 2
                base = new_name
                while f"{base}_{counter}" in new_names.values():
                    counter += 1
                new_name = f"{base}_{counter}"
            column_map[col] = new_name
            new_names[col] = new_name

        df_renamed = df.rename(column_map)
        logger.info(f"Standardized columns: {column_map}")
        return df_renamed, column_map

    # ── Factor Coercion ─────────────────────────────────────────────

    def coerce_factors(
        self,
        df: pl.DataFrame,
        subject_col: str,
        treatment_col: str,
    ) -> pl.DataFrame:
        """Coerce subject and treatment columns to Categorical dtype.
        
        Warns if integer columns are being coerced (e.g., numeric mouse IDs).
        
        Args:
            df: Input DataFrame.
            subject_col: Subject/random effect column name.
            treatment_col: Treatment/fixed effect column name.
            
        Returns:
            DataFrame with categorical factors.
        """
        for col_name, role in [(subject_col, "subject"), (treatment_col, "treatment")]:
            if col_name not in df.columns:
                raise ValueError(
                    f"{role.capitalize()} column '{col_name}' not found. "
                    f"Available columns: {df.columns}"
                )

            dtype = df[col_name].dtype
            if dtype in (pl.Int8, pl.Int16, pl.Int32, pl.Int64,
                         pl.UInt8, pl.UInt16, pl.UInt32, pl.UInt64):
                self._add_warning(
                    f"Column '{col_name}' ({role}) has integer dtype ({dtype}). "
                    f"Auto-coercing to categorical factor."
                )

            df = df.with_columns(
                pl.col(col_name).cast(pl.Utf8).cast(pl.Categorical).alias(col_name)
            )
            n_levels = df[col_name].n_unique()
            logger.info(
                f"Coerced '{col_name}' ({role}) to Categorical ({n_levels} levels)"
            )

        return df

    def coerce_response(
        self, df: pl.DataFrame, response_col: str
    ) -> pl.DataFrame:
        """Cast response variable to Float64.
        
        Args:
            df: Input DataFrame.
            response_col: Response variable column name.
            
        Returns:
            DataFrame with Float64 response column.
            
        Raises:
            ValueError: If the column cannot be cast to numeric.
        """
        if response_col not in df.columns:
            raise ValueError(
                f"Response column '{response_col}' not found. "
                f"Available columns: {df.columns}"
            )

        try:
            df = df.with_columns(
                pl.col(response_col).cast(pl.Float64).alias(response_col)
            )
        except pl.exceptions.InvalidOperationError as e:
            raise ValueError(
                f"Cannot convert response column '{response_col}' to numeric: {e}"
            )

        # Check for and report missing values
        n_null = df[response_col].null_count()
        if n_null > 0:
            self._add_warning(
                f"Response column '{response_col}' contains {n_null} missing values "
                f"({n_null / df.height * 100:.1f}%). These will be excluded from analysis."
            )

        logger.info(f"Coerced '{response_col}' to Float64")
        return df

    # ── Distribution Profiling ──────────────────────────────────────

    def profile_distribution(
        self,
        df: pl.DataFrame,
        response_col: str,
        outcome_type: Optional[OutcomeType] = None,
    ) -> DistributionProfile:
        """Profile the distribution of the response variable.
        
        Computes summary statistics, skewness, and overdispersion metrics.
        Automatically detects outcome type if not specified.
        
        Args:
            df: Input DataFrame.
            response_col: Response variable column name.
            outcome_type: Override outcome type. Auto-detected if None.
            
        Returns:
            DistributionProfile with computed metrics.
        """
        series = df[response_col].drop_nulls()

        # Compute basic statistics
        mean_val = series.mean()
        var_val = series.var()
        std_val = series.std()
        min_val = series.min()
        max_val = series.max()
        n_obs = series.len()
        n_missing = df[response_col].null_count()

        # Skewness: E[(X - μ)^3] / σ^3
        skewness = float(
            ((series - mean_val) / std_val).pow(3).mean()
        ) if std_val > 0 else 0.0

        # Kurtosis: E[(X - μ)^4] / σ^4 - 3
        kurtosis = float(
            ((series - mean_val) / std_val).pow(4).mean() - 3
        ) if std_val > 0 else 0.0

        all_positive = min_val > 0
        
        # Check if values are integer-valued (even if stored as float)
        is_integer_valued = bool(
            series.cast(pl.Float64)
            .map_elements(lambda x: x == int(x) if x is not None else True, return_dtype=pl.Boolean)
            .all()
        )

        # Auto-detect outcome type if not provided
        if outcome_type is None:
            if is_integer_valued and min_val >= 0:
                outcome_type = OutcomeType.DISCRETE
                logger.info(
                    f"Auto-detected outcome type: DISCRETE (integer-valued, non-negative)"
                )
            else:
                outcome_type = OutcomeType.CONTINUOUS
                logger.info(
                    f"Auto-detected outcome type: CONTINUOUS"
                )

        # Overdispersion analysis (for count data)
        overdispersion_ratio = None
        is_overdispersed = None
        if outcome_type == OutcomeType.DISCRETE and mean_val > 0:
            overdispersion_ratio = var_val / mean_val
            is_overdispersed = overdispersion_ratio > self.OVERDISPERSION_THRESHOLD
            logger.info(
                f"Overdispersion ratio (σ²/μ): {overdispersion_ratio:.3f} "
                f"(threshold={self.OVERDISPERSION_THRESHOLD}, overdispersed={is_overdispersed})"
            )

        # Recommend model families
        recommended = self._recommend_model_families(
            outcome_type, skewness, all_positive, is_overdispersed
        )

        profile = DistributionProfile(
            outcome_type=outcome_type,
            mean=mean_val,
            variance=var_val,
            std_dev=std_val,
            skewness=skewness,
            kurtosis=kurtosis,
            min_value=min_val,
            max_value=max_val,
            n_obs=n_obs,
            n_missing=n_missing,
            all_positive=all_positive,
            is_integer_valued=is_integer_valued,
            overdispersion_ratio=overdispersion_ratio,
            is_overdispersed=is_overdispersed,
            recommended_families=recommended,
        )

        logger.info(
            f"Distribution profile for '{response_col}': "
            f"mean={mean_val:.3f}, var={var_val:.3f}, skew={skewness:.3f}, "
            f"type={outcome_type.value}, recommended={recommended}"
        )
        return profile

    def _recommend_model_families(
        self,
        outcome_type: OutcomeType,
        skewness: float,
        all_positive: bool,
        is_overdispersed: Optional[bool],
    ) -> list[str]:
        """Recommend model families based on distribution characteristics.
        
        Args:
            outcome_type: Continuous or discrete.
            skewness: Computed skewness.
            all_positive: Whether all values are > 0.
            is_overdispersed: Overdispersion flag (for count data).
            
        Returns:
            List of recommended model family strings.
        """
        families = []

        if outcome_type == OutcomeType.CONTINUOUS:
            families.append("Gaussian_LMM")
            if all_positive and abs(skewness) > 0.5:
                families.append("Gamma_GLMM")
                logger.info(
                    "Gamma GLMM recommended: positive data with notable skewness"
                )
            elif all_positive:
                families.append("Gamma_GLMM")
        else:  # DISCRETE
            families.append("Poisson_GLMM")
            if is_overdispersed:
                families.append("NegBinomial_GLMM")
                logger.info(
                    "Negative Binomial GLMM recommended: overdispersion detected"
                )

        return families

    # ── Missingness Profile ─────────────────────────────────────────

    def get_missingness_profile(self, df: pl.DataFrame) -> pl.DataFrame:
        """Compute missingness statistics for all columns.
        
        Args:
            df: Input DataFrame.
            
        Returns:
            DataFrame with columns: column_name, dtype, null_count, null_pct, n_unique.
        """
        profiles = []
        for col in df.columns:
            null_count = df[col].null_count()
            profiles.append({
                "column_name": col,
                "dtype": str(df[col].dtype),
                "null_count": null_count,
                "null_pct": round(null_count / df.height * 100, 2) if df.height > 0 else 0.0,
                "n_unique": df[col].n_unique(),
            })
        return pl.DataFrame(profiles)

    # ── Full Pipeline Execution ─────────────────────────────────────

    def run(
        self,
        df: pl.DataFrame,
        subject_col: str,
        treatment_col: str,
        response_col: str,
        outcome_type: Optional[OutcomeType] = None,
        standardize_names: bool = True,
    ) -> PreprocessingResult:
        """Execute the full preprocessing pipeline.
        
        Steps:
        1. Standardize column names to snake_case (optional)
        2. Coerce subject and treatment to Categorical
        3. Coerce response to Float64
        4. Drop rows with missing response values
        5. Profile response distribution
        
        Args:
            df: Raw input DataFrame.
            subject_col: Column name for subject/random effect.
            treatment_col: Column name for treatment/fixed effect.
            response_col: Column name for response variable.
            outcome_type: Override outcome type detection.
            standardize_names: Whether to standardize column names.
            
        Returns:
            PreprocessingResult with cleaned data and metadata.
        """
        self._warnings = []
        original_columns = df.columns.copy()
        column_map = {}

        # Step 1: Standardize column names
        if standardize_names:
            df, column_map = self.standardize_columns(df)
            # Update column references to use standardized names
            subject_col = column_map.get(subject_col, subject_col)
            treatment_col = column_map.get(treatment_col, treatment_col)
            response_col = column_map.get(response_col, response_col)

        # Step 2: Factor coercion
        df = self.coerce_factors(df, subject_col, treatment_col)

        # Step 3: Response coercion
        df = self.coerce_response(df, response_col)

        # Step 4: Drop rows with missing response
        n_before = df.height
        df = df.drop_nulls(subset=[response_col])
        n_dropped = n_before - df.height
        if n_dropped > 0:
            self._add_warning(
                f"Dropped {n_dropped} rows with missing response values"
            )

        # Step 5: Profile distribution
        profile = self.profile_distribution(df, response_col, outcome_type)

        result = PreprocessingResult(
            df=df,
            subject_col=subject_col,
            treatment_col=treatment_col,
            response_col=response_col,
            outcome_type=profile.outcome_type,
            profile=profile,
            original_columns=original_columns,
            standardized_columns=column_map,
            warnings=self._warnings.copy(),
        )

        logger.info(
            f"Preprocessing complete: {df.height} rows, "
            f"outcome={profile.outcome_type.value}, "
            f"recommended_families={profile.recommended_families}"
        )
        return result
