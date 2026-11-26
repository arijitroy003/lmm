from io import BytesIO
from pathlib import Path
import json
import shutil
import subprocess
import polars as pl
import pytest
from pipeline.preprocessing import read_dataset, prepare_legacy as prepare
from pipeline.storage import Store
from pipeline.engine import run_models


@pytest.fixture
def raw():
    return pl.DataFrame({"mouse": [1, 1, 2, 2, 3, 3], "tx": ["a", "b"] * 3,
                         "value": [1.2, 2.5, 3.1, 4.4, 2.2, 5.3]})


def test_ingestion_formats_and_windows_path(raw):
    from openpyxl import Workbook
    csv = raw.write_csv().encode()
    assert read_dataset(csv, r"C:\input\Data.CSV").equals(raw)
    parquet = BytesIO()
    raw.write_parquet(parquet)
    assert read_dataset(parquet.getvalue(), "data.parquet").equals(raw)
    wb = Workbook()
    ws = wb.active
    ws.append(raw.columns)
    for row in raw.iter_rows():
        ws.append(row)
    xlsx = BytesIO()
    wb.save(xlsx)
    assert read_dataset(xlsx.getvalue(), r"C:\input\Data.xlsx").equals(raw)


def test_collision_and_empty():
    with pytest.raises(ValueError, match="collide"):
        read_dataset(b"Mouse ID,mouse-id\n1,2\n", "data.csv")
    with pytest.raises(ValueError):
        read_dataset(b"", "empty.csv")


def test_factors_profile(raw):
    result = prepare(raw, "mouse", "tx", "value")
    assert result.frame.schema["Mouse"] == pl.Categorical
    assert result.frame.schema["TX"] == pl.Categorical
    assert result.profile["outcome_type"] == "continuous"
    assert result.profile["strictly_positive"]
    assert result.profile["row_count"] == 6


@pytest.mark.parametrize("values", [[-1, 2, 3, 4, 5, 6], [1.2, 2, 3, 4, 5, 6]])
def test_bad_counts(raw, values):
    data = raw.with_columns(pl.Series("value", values, dtype=pl.Float64))
    with pytest.raises(ValueError, match="nonnegative integers"):
        prepare(data, "mouse", "tx", "value", "discrete")


def test_missing_explicit_policy(raw):
    raw = raw.with_columns(pl.Series("value", [None, float("inf"), 3.1, 4.4, 2.2, 5.3]))
    with pytest.raises(ValueError, match="2 rows"):
        prepare(raw, "mouse", "tx", "value")
    result = prepare(raw, "mouse", "tx", "value", missing="drop")
    assert result.profile["dropped_rows"] == 2
    assert result.frame.height == 4


def test_invalid_design(raw):
    with pytest.raises(ValueError, match="distinct"):
        prepare(raw, "mouse", "mouse", "value")
    with pytest.raises(ValueError, match="repeated"):
        prepare(raw.with_columns(pl.Series("mouse", range(6))), "mouse", "tx", "value")
    with pytest.raises(ValueError, match="constant"):
        prepare(raw.with_columns(pl.lit(1).alias("value")), "mouse", "tx", "value")


def mock_result():
    return {"status": "completed", "models": [{"family": "Gaussian_LMM", "estimation_method": "REML",
            "stage": "final", "selected": True, "status": "ok", "aic": 12.3,
            "diagnostics": {"uniformity_p_value": .3, "dispersion_p_value": .4, "outliers_p_value": .5, "overall_pass": True}}],
            "anova": [{"term": "TX", "statistic": 2.5, "p_value": .1}],
            "emmeans": [{"TX": "a", "emmean": 2.}], "pairwise": []}


def test_storage_roundtrip(raw, tmp_path):
    store = Store(tmp_path)
    prepared = prepare(raw, "mouse", "tx", "value")
    uid = store.save_upload(raw.write_csv().encode(), "test.csv", raw, prepared, {})
    jid = store.start_job(uid)
    store.save_result(uid, jid, mock_result())
    with store.connect() as con:
        assert con.execute("SELECT count(*) FROM fact_measurements").fetchone()[0] == 6
        assert con.execute("SELECT aic FROM dim_model_runs").fetchone()[0] == 12.3
        assert con.execute("SELECT overall_pass FROM fact_model_diagnostics").fetchone()[0]
        assert con.execute("SELECT term FROM fact_anova_emmeans").fetchone()[0] == "TX"
    assert store.history()["status"][0] == "completed"
    assert (tmp_path / "uploads" / uid / "original.bin").exists()


def test_result_transaction_rolls_back(raw, tmp_path):
    store = Store(tmp_path)
    uid = store.save_upload(b"test", "test.csv", raw, prepare(raw, "mouse", "tx", "value"), {})
    jid = store.start_job(uid)
    result = mock_result()
    result["models"].append({})
    with pytest.raises(KeyError):
        store.save_result(uid, jid, result)
    with store.connect() as con:
        assert con.execute("SELECT count(*) FROM dim_model_runs").fetchone()[0] == 0
    store.fail_job(jid, "test failure")
    assert store.history()["status"][0] == "failed"


def test_engine_missing_and_timeout(raw, monkeypatch):
    p = prepare(raw, "mouse", "tx", "value")
    monkeypatch.setattr("pipeline.engine.shutil.which", lambda _: None)
    with pytest.raises(RuntimeError, match="Rscript is unavailable"):
        run_models(p)
    monkeypatch.setattr("pipeline.engine.shutil.which", lambda _: "/fake/Rscript")
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("Rscript", 1)
    monkeypatch.setattr("pipeline.engine.subprocess.run", timeout)
    with pytest.raises(RuntimeError, match="time limit"):
        run_models(p, timeout=1)


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("Rscript") is None, reason="R is not installed")
@pytest.mark.parametrize("outcome", ["continuous", "discrete"])
def test_real_r_models(outcome):
    import random
    rng = random.Random(35)
    rows = []
    for mouse in range(30):
        intercept = rng.gauss(0, 3)
        for tx in ("a", "b"):
            for _ in range(4):
                value = 30 + intercept + (5 if tx == "b" else 0) + rng.gauss(0, 1.5)
                if outcome == "discrete":
                    value = int(rng.gammavariate(1.5, max(value, 1) / 1.5))
                rows.append((mouse, tx, value))
    raw = pl.DataFrame(rows, schema=["mouse", "tx", "value"], orient="row")
    from protocol3_data import prepared
    result = run_models(prepared("Gaussian_LMM" if outcome == "continuous" else "NegBinomial_GLMM"), simulations=250)
    assert result["status"] == "completed"
    screening = [m for m in result["models"] if m["stage"] == "screening"]
    assert all(m["estimation_method"] == "ML" for m in screening)
    assert result["provenance"]["contrasts"] == ["contr.sum", "contr.poly"]
    assert result["anova"] and result["emmeans"] and result["pairwise"] == []
    diagnostics = result["models"][-1]["diagnostics"]
    assert "error" not in diagnostics
    for metric in ("uniformity_p_value", "dispersion_p_value", "outliers_p_value"):
        assert 0 <= diagnostics[metric] <= 1
    if result["selected_family"] == "Gaussian_LMM":
        assert result["models"][-1]["estimation_method"] == "REML"
    if outcome == "discrete":
        assert any(m["family"] == "NegBinomial_GLMM" for m in screening)



def test_noncompleted_status_is_preserved(raw, tmp_path):
    store = Store(tmp_path)
    uid = store.save_upload(b"test", "test.csv", raw, prepare(raw, "mouse", "tx", "value"), {})
    jid = store.start_job(uid)
    store.save_result(uid, jid, {"status": "no_valid_model", "models": []})
    assert store.history()["status"][0] == "no_valid_model"


def test_engine_protocol_with_spaces(raw, tmp_path, monkeypatch):
    from pathlib import Path
    prepared = prepare(raw, "mouse", "tx", "value")
    monkeypatch.setattr("pipeline.engine.shutil.which", lambda _: "/path with spaces/Rscript")
    def fake_run(args, **kwargs):
        assert args[0] == "/path with spaces/Rscript"
        assert kwargs["timeout"] == 600
        config = json.loads(Path(args[3]).read_text())
        assert config["seed"] == 42
        assert config["outcome_type"] == "continuous"
        assert pl.read_csv(args[2]).height == 6
        Path(args[4]).write_text(json.dumps(mock_result()))
        return subprocess.CompletedProcess(args, 0, "", "test log")
    monkeypatch.setattr("pipeline.engine.subprocess.run", fake_run)
    assert run_models(prepared)["engine_log"] == "test log"
