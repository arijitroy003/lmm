"""Presentation-only p-value labels; numeric evidence is never rounded."""
import math
from numbers import Real

import polars as pl


P_VALUE_POLICY = "Full stored precision from 0.0001 through 1; <0.0001 below. Numeric JSON/CSV values are unrounded."


def is_p_value(name):
    return name == "p.value" or name.endswith("p_value") or name.startswith("Pr(")


def format_p_value(value):
    """Return a readable label, keeping the shortest lossless float representation."""
    if value is None:
        return "—"
    if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value) or not 0 <= value <= 1:
        return "Invalid"
    if value < 0.0001:
        return "<0.0001"
    return str(float(value))


def report_records(records):
    """Copy table rows, formatting p columns without changing other estimates."""
    return [{name: format_p_value(value) if is_p_value(name) else value
             for name, value in record.items()} for record in records]


def table_csv(records, *, readable=False):
    return pl.from_dicts(report_records(records) if readable else records).write_csv()
