import io
import math
import shutil
import subprocess

import polars as pl
import pytest

from pipeline.reporting import format_p_value, report_records, table_csv
from pipeline.workflow import assessment


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("Rscript") is None, reason="R is not installed")
def test_r_result_serialization_roundtrips_double_precision():
    subprocess.run(["Rscript", "tests/test_reporting.R"], check=True, capture_output=True, text=True)


@pytest.mark.parametrize("value,expected", [
    (0, "<0.0001"), (1.026396835e-49, "<0.0001"),
    (math.nextafter(0.0001, 0), "<0.0001"), (0.0001, "0.0001"),
    (math.nextafter(0.0001, 1), "0.00010000000000000002"),
    (0.049999999999999996, "0.049999999999999996"), (0.05, "0.05"),
    (0.9583712345678912, "0.9583712345678912"), (0.99999999, "0.99999999"),
    (1, "1.0"), (None, "—"), (-0.01, "Invalid"), (1.01, "Invalid"),
    (math.nan, "Invalid"), (math.inf, "Invalid"), (True, "Invalid"), ("0.1", "Invalid"),
])
def test_p_value_display(value, expected):
    assert format_p_value(value) == expected


def test_display_does_not_change_numeric_data():
    records = [{"p_value": 1.026396835e-49, "p.value": 0.95837,
                "uniformity_p_value": .48094, "Pr(>|t|)": .000001,
                "Pr(>|z|)": .123456789, "estimate": 12.3456789}]
    display = report_records(records)
    assert display == [{"p_value": "<0.0001", "p.value": "0.95837",
                        "uniformity_p_value": "0.48094", "Pr(>|t|)": "<0.0001",
                        "Pr(>|z|)": "0.123456789", "estimate": 12.3456789}]
    assert records[0]["p_value"] == 1.026396835e-49
    assert pl.read_csv(io.StringIO(table_csv(records))).to_dicts() == records
    assert "<0.0001" in table_csv(records, readable=True)


def test_diagnostic_warnings_use_threshold_without_changing_decision():
    from test_workflow import result
    evidence = result()
    evidence["models"][0]["diagnostics"]["dispersion_p_value"] = 1e-49
    hard, warnings = assessment(evidence, "screening")
    assert not hard
    assert warnings == ["dispersion p value <0.0001 is below 0.05."]
    evidence["models"][0]["diagnostics"]["dispersion_p_value"] = 0.049999999999999996
    assert "0.049999999999999996" in assessment(evidence, "screening")[1][0]
    evidence["models"][0]["diagnostics"]["dispersion_p_value"] = 0.05
    assert not assessment(evidence, "screening")[1]
