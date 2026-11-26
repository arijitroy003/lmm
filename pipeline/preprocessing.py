from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
import re
import numpy as np
import polars as pl

MAX_BYTES = 200 * 1024 * 1024


def distribution_summary(data: pl.DataFrame) -> dict:
    """Descriptive evidence on the exact retained analysis rows, not model selection cutoffs."""
    y = data["Response"]
    counts, edges = np.histogram(y.to_numpy(), bins=15)
    return dict(
        response_summary=dict(minimum=y.min(), q1=y.quantile(.25, interpolation="linear"),
                              median=y.median(), mean=y.mean(),
                              q3=y.quantile(.75, interpolation="linear"), maximum=y.max()),
        subject_counts=data.group_by("Mouse").len(name="observations").sort("Mouse").to_dicts(),
        treatment_counts=data.group_by("TX").len(name="observations").sort("TX").to_dicts(),
        histogram=[dict(lower=float(edges[i]), upper=float(edges[i + 1]), count=int(n))
                   for i, n in enumerate(counts)],
    )


@dataclass
class Prepared:
    frame: pl.DataFrame
    profile: dict
    warnings: list[str]
    exclusions: list[dict] = field(default_factory=list)


def read_dataset(content: bytes, filename: str) -> pl.DataFrame:
    if not content or len(content) > MAX_BYTES:
        raise ValueError("Upload must contain data and be at most 200 MiB.")
    ext = Path(filename.replace("\\", "/")).suffix.lower()
    source = BytesIO(content)
    if ext == ".csv":
        df = pl.read_csv(source, infer_schema_length=None)
    elif ext == ".parquet":
        df = pl.read_parquet(source)
    elif ext in {".xlsx", ".xls"}:
        df = pl.read_excel(source, engine="calamine")
    else:
        raise ValueError("Supported formats: CSV, Excel (.xls/.xlsx), Parquet.")
    if df.is_empty():
        raise ValueError("The dataset has no observations.")
    names = [re.sub(r"[^a-z0-9]+", "_", str(c).lower()).strip("_") or "column" for c in df.columns]
    if len(set(names)) != len(names):
        raise ValueError("Column names collide after snake_case normalization. Rename them first.")
    renamed = df.rename(dict(zip(df.columns, names)))
    renamed._source_names = dict(zip(names, df.columns))
    return renamed


def prepare_legacy(df: pl.DataFrame, subject: str, treatment: str, response: str,
            outcome: str = "auto", missing: str = "error") -> Prepared:
    if outcome not in {"auto", "continuous", "discrete"} or missing not in {"error", "drop"}:
        raise ValueError("Invalid outcome type or missing-data policy.")
    if len({subject, treatment, response}) != 3:
        raise ValueError("Select three distinct columns.")
    if not {subject, treatment, response}.issubset(df.columns):
        raise ValueError("A selected column is missing.")
    warnings = []
    for col in (subject, treatment):
        if df.schema[col].is_numeric():
            warnings.append(f"{col}: numeric identifiers converted to categorical labels.")
    data = df.select(pl.col(subject).cast(pl.String).str.strip_chars().replace("", None).alias("Mouse"),
                     pl.col(treatment).cast(pl.String).str.strip_chars().replace("", None).alias("TX"),
                     pl.col(response).cast(pl.Float64, strict=False).alias("Response"))
    invalid = data.filter(pl.any_horizontal(pl.all().is_null()) | ~pl.col("Response").is_finite())
    if invalid.height and missing == "error":
        raise ValueError(f"{invalid.height} rows have missing identifiers or invalid/non-finite responses. Fix them or explicitly choose drop.")
    data = data.filter(pl.all_horizontal(pl.all().is_not_null()) & pl.col("Response").is_finite())
    if data.height < 4:
        raise ValueError("At least four complete observations are required.")
    if data["Mouse"].n_unique() < 2 or data["Mouse"].n_unique() >= data.height:
        raise ValueError("Need at least two subjects and repeated observations within subjects.")
    if data["TX"].n_unique() < 2:
        raise ValueError("Need at least two treatment levels.")
    if data.height <= data["TX"].n_unique():
        raise ValueError("Insufficient observations for the treatment effects.")
    y = data["Response"]
    if y.n_unique() < 2:
        raise ValueError("The response is constant.")
    is_count = bool(((y >= 0) & (y == y.floor())).all())
    kind = ("discrete" if is_count else "continuous") if outcome == "auto" else outcome
    if kind == "discrete" and not is_count:
        raise ValueError("Count responses must be nonnegative integers.")
    if outcome == "auto":
        warnings.append(f"Detected {kind}; confirm this matches the experimental endpoint. Integer measurements may be continuous.")
    mean, variance = y.mean(), y.var(ddof=1)
    ratio = variance / mean if mean > 0 else None
    if invalid.height:
        warnings.append(f"Dropped {invalid.height} invalid rows; all candidates use the same retained rows.")
    if data["Mouse"].n_unique() < 5:
        warnings.append("Fewer than five subjects: random-effect estimates may be unstable.")
    if kind == "continuous" and not (y > 0).all():
        warnings.append("Gamma candidate is ineligible because responses are not all strictly positive.")
    profile = dict(outcome_type=kind, response_name=response, row_count=data.height,
                   dropped_rows=invalid.height, subjects=data["Mouse"].n_unique(),
                   treatments=data["TX"].n_unique(), mean=mean, variance=variance,
                   skewness=y.skew(), strictly_positive=bool((y > 0).all()),
                   variance_mean_ratio=ratio, overdispersion_hint=kind == "discrete" and ratio is not None and ratio > 1.25)
    profile.update(distribution_summary(data))
    return Prepared(data.with_columns(pl.col("Mouse", "TX").cast(pl.Categorical)), profile, warnings)


def prepare(df: pl.DataFrame, subject: str, treatment: str, response: str | None,
            outcome: str = "auto", missing: str = "error", *, section: str | None = None,
            fov: str | None = None, scale: str = "unbounded", successes: str | None = None,
            trials: str | None = None, condition_labels: dict | None = None,
            condition_order: list | None = None) -> Prepared:
    """Protocol 3 preparation; source-row decisions are shared with the review UI."""
    if not section or not fov:
        raise ValueError("Protocol 3 requires Section and FOV column mappings.")
    if outcome not in {"auto", "continuous", "discrete", "bounded", "binomial_counts"} or missing not in {"error", "drop"}:
        raise ValueError("Invalid outcome type or missing-data policy.")
    if scale not in {"unbounded", "percent", "proportion"}:
        raise ValueError("Choose unbounded, percent, or proportion scale.")
    counts = outcome == "binomial_counts" or bool(successes or trials)
    if counts and (not successes or not trials):
        raise ValueError("Successes and trials columns are required.")
    if not counts and not response:
        raise ValueError("A response column is required.")
    if outcome == "bounded" and scale == "unbounded":
        raise ValueError("Bounded outcomes require percent or proportion scale.")
    if outcome == "discrete" and scale != "unbounded":
        raise ValueError("Choose a bounded outcome for percentages/proportions, not counts.")
    mapping = {"Animal": subject, "Condition": treatment, "Section": section, "FOV": fov}
    numeric = {"Successes": successes, "Trials": trials} if counts else {"Response": response}
    columns = list(mapping.values()) + list(numeric.values())
    if len(set(columns)) != len(columns) or not set(columns).issubset(df.columns):
        raise ValueError("Select distinct existing columns for all analysis roles.")
    data = df.select(pl.int_range(2, df.height + 2).alias("SourceRow"),
        *[(pl.when(pl.col(v).is_finite()).then(pl.col(v).cast(pl.String)).otherwise(None) if df.schema[v].is_float() else pl.col(v).cast(pl.String)).str.strip_chars().replace("", None).alias(k) for k,v in mapping.items()],
        *[pl.col(v).cast(pl.Float64, strict=False).alias(k) for k,v in numeric.items()])
    invalid = pl.any_horizontal([pl.col(k).is_null() for k in mapping]) | pl.any_horizontal([
        pl.col(k).is_null() | ~pl.col(k).is_finite() for k in numeric])
    if counts:
        invalid = invalid | (pl.col("Trials") <= 0) | (pl.col("Successes") < 0) | (pl.col("Successes") > pl.col("Trials")) | (pl.col("Successes") != pl.col("Successes").floor()) | (pl.col("Trials") != pl.col("Trials").floor())
    elif scale != "unbounded":
        invalid = invalid | (pl.col("Response") < 0) | (pl.col("Response") > (100 if scale == "percent" else 1))
    elif outcome == "discrete":
        invalid = invalid | (pl.col("Response") < 0) | (pl.col("Response") != pl.col("Response").floor())
    excluded = data.filter(invalid.fill_null(True))
    if excluded.height and missing == "error":
        raise ValueError(f"{excluded.height} rows have missing identifiers or invalid/non-finite responses, bounds, or denominators. Fix them or explicitly choose drop.")
    data = data.filter(~invalid.fill_null(True))
    if data.height < 4:
        raise ValueError("At least four complete observations are required.")
    if data.select(pl.struct("Animal", "Section", "FOV").is_duplicated().any()).item():
        raise ValueError("Duplicate Animal–Section–FOV identifiers: each FOV must be one observation.")
    if counts:
        scale = "percent" if scale == "percent" else "proportion"
        data = data.with_columns((pl.col("Successes") / pl.col("Trials") * (100 if scale == "percent" else 1)).alias("Response"))
    levels = sorted(data["Condition"].unique().to_list())
    labels = condition_labels or {x:x for x in levels}
    all_labels = dict(labels)
    if not set(levels).issubset(labels) or any(not isinstance(x,str) or not x.strip() for x in labels.values()) or len(set(labels.values())) != len(labels):
        raise ValueError("Condition labels must name every retained level uniquely.")
    labels = {k:labels[k] for k in levels}
    order = condition_order or list(labels.values())
    if set(order).issubset(set(all_labels.values())):
        order = [label for label in order if label in labels.values()]
    if len(order) != len(levels) or set(order) != set(labels.values()):
        raise ValueError("Condition order must contain each displayed condition exactly once.")
    data = data.with_columns(pl.col("Condition").replace_strict(labels))
    # Legacy aliases keep existing storage/read interfaces stable; model input uses explicit names.
    data = data.with_columns(pl.col("Animal").alias("Mouse"), pl.col("Condition").alias("TX"))
    legacy = prepare_legacy(data, "Animal", "Condition", "Response", "continuous" if scale != "unbounded" or counts else outcome, "error")
    kind = "binomial_counts" if counts else "bounded" if scale != "unbounded" else legacy.profile["outcome_type"]
    warnings = legacy.warnings
    warnings = [w for w in warnings if not (kind in {"bounded","binomial_counts"} and "Gamma" in w)]
    if excluded.height:
        warnings.append(f"Dropped {excluded.height} invalid rows; all candidates use the same retained rows.")
    if scale == "unbounded" and data["Response"].min() >= 0 and data["Response"].max() <= 100:
        warnings.append("Values fall within 0–100. Confirm whether this is a percentage; bounded scale is never assumed.")
    section_counts = data.group_by("Animal", "Section").len(name="fields_of_view").sort("Animal", "Section")
    if section_counts.height >= data.height:
        raise ValueError("Need repeated FOV observations within sections to estimate the nested model.")
    if section_counts.group_by("Animal").len()["len"].max() < 2:
        raise ValueError("At least some animals require multiple sections to distinguish Animal and Section variance.")
    animal_conditions = data.group_by("Animal").agg(pl.col("Condition").n_unique().alias("conditions"))
    design = "between animals" if animal_conditions["conditions"].max() == 1 else "within animals" if animal_conditions["conditions"].min() > 1 else "mixed within/between animals"
    data = data.with_columns((pl.col("Response") / (100 if scale == "percent" else 1)).alias("ModelResponse"))
    profile = dict(legacy.profile, schema_version=3, outcome_type=kind, scale=scale,
        response_name=response if not counts else f"{successes} / {trials}", dropped_rows=excluded.height,
        sections=section_counts.height, fields_of_view=data.height, design=design,
        original_column_names=getattr(df, "_source_names", dict(zip(df.columns, df.columns))),
        mappings={**mapping, **numeric},
        condition_levels=order, condition_labels=labels,
        animal_condition_counts=data.group_by("Animal", "Condition").len(name="observations").sort("Animal", "Condition").to_dicts(),
        animals_per_condition=data.group_by("Condition").agg(pl.col("Animal").n_unique().alias("animals")).sort("Condition").to_dicts(),
        section_counts=section_counts.to_dicts(),
        sections_per_animal=section_counts.group_by("Animal").len(name="sections").sort("Animal").to_dicts(),
        boundary_fraction=float(((data["ModelResponse"] <= .05) | (data["ModelResponse"] >= .95)).mean()) if kind == "bounded" else None)
    exclusions = [{**{k: (None if isinstance(v, float) and not np.isfinite(v) else v) for k,v in r.items()},"reason":"Missing identifier or invalid response/bounds/denominator"} for r in excluded.to_dicts()]
    return Prepared(data, profile, warnings, exclusions)
