import base64
import threading
import io
import json
import shutil
import sys
import time
import zipfile
from pathlib import Path
import polars as pl
import pytest
from pipeline import engine
from pipeline.workflow import Workflow
from pipeline.worker import Worker


@pytest.fixture
def environment(monkeypatch):
    monkeypatch.setattr(engine, "engine_identity", lambda: "engine-v1")
    monkeypatch.setattr(engine, "runtime_info", lambda: {"available": True, "R": "test R"})


@pytest.fixture
def workflow(tmp_path, environment):
    return Workflow(tmp_path)


def create(w, parent=None, **overrides):
    from pipeline.preprocessing import read_dataset, prepare
    content = Path("examples/protocol3-continuous.csv").read_bytes()
    raw = read_dataset(content, "continuous.csv")
    config = dict(subject="mouse", treatment="tx", response="intensity", section="section", fov="fov", outcome="continuous", missing="error", simulations=250, seed=42, additive=False, timeout=10)
    config.update(overrides)
    prepared = prepare(raw, config["subject"], config["treatment"], config["response"], config["outcome"], config["missing"], section=config["section"], fov=config["fov"])
    return w.create(content, "continuous.csv", raw, prepared, config, parent)


def approve(w, rid, gate, reason=""):
    w.approve(rid, gate, w.get(rid)["revision_hash"], rationale=reason)


def result(stage="screen", warning=False, invalid=False):
    m = dict(family="Gaussian_LMM", estimation_method="ML" if stage == "screen" else "REML",
             stage="screening" if stage == "screen" else "final", selected=True,
             status="invalid" if invalid else "ok", aic=10., bic=11., log_likelihood=-3.,
             converged=not invalid, hessian_positive_definite=True, singular_fit_warning=False,
             diagnostics=dict(uniformity_p_value=.5, dispersion_p_value=.01 if warning else .5,
                              outliers_p_value=.5, overall_pass=not warning, residual_plot=f"{stage}-residuals.png"))
    r = dict(status="screened" if stage == "screen" else "completed", selected_family="Gaussian_LMM", models=[m], warnings=[])
    if stage == "final":
        r.update(anova=[dict(term="TX", statistic=10., p_value=.01)], emmeans=[dict(TX="a", emmean=2.)], pairwise=[{"contrast": "a-b", "estimate": 1., "p.value": .01}])
    return r


def fake_execute(warning=False, invalid_screen=False, invalid_final=False):
    def execute(frame, config, directory, on_event, cancelled):
        stage = config["mode"]
        if cancelled():
            raise engine.AnalysisCancelled("test cancellation")
        on_event("fit_started", stage)
        if stage == "screen":
            (directory / "checkpoint.rds").write_bytes(b"trusted local checkpoint")
        else:
            assert Path(config["checkpoint_path"]).read_bytes() == b"trusted local checkpoint"
        r = result(stage, warning, invalid_screen if stage == "screen" else invalid_final)
        (directory / f"{stage}-residuals.png").write_bytes(base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a1xkAAAAASUVORK5CYII="))
        (directory / "result.json").write_text(json.dumps(r))
        on_event("result_saved", stage)
        return r
    return execute


def screen(w, rid, execute=None):
    approve(w, rid, 1)
    approve(w, rid, 2)
    Worker(w.directory, execute or fake_execute()).run_once()


def test_gates_persist_and_export(workflow):
    w = workflow; rid = create(w)
    with pytest.raises(ValueError, match="locked"):
        approve(w, rid, 3)
    with pytest.raises(ValueError, match="four"):
        w.export(rid, w.get(rid)["revision_hash"])
    screen(w, rid)
    assert Workflow(w.directory).get(rid)["status"] == "model_review"
    assert len(w.records("workflow_attempts", rid)) == 1
    approve(w, rid, 3)
    with pytest.raises(ValueError, match="locked"):
        approve(w, rid, 3)
    Worker(w.directory, fake_execute()).run_once()
    assert w.get(rid)["status"] == "results_review"
    approve(w, rid, 4)
    package = zipfile.ZipFile(io.BytesIO(w.export(rid, w.get(rid)["revision_hash"])))
    manifest = json.loads(package.read("manifest.json"))
    assert [a[0] for a in manifest["approvals"]] == [1, 2, 3, 4]
    assert not manifest["provisional"]
    assert {"results.json", "screening.json", "emmeans.csv", "pairwise.csv"}.issubset(package.namelist())
    assert pl.read_csv(io.BytesIO(package.read("anova.csv")))["p_value"][0] == .01
    assert pl.read_csv(io.BytesIO(package.read("pairwise.csv")))["p.value"][0] == .01
    assert "anova-report.csv" in package.namelist()
    with w.connect() as con:
        assert con.execute("SELECT count(*) FROM dim_model_runs").fetchone()[0] == 2


def test_exports_preserve_p_values(workflow):
    w = workflow; rid = create(w)
    def precise(frame, config, directory, **kwargs):
        r = fake_execute()(frame, config, directory, **kwargs)
        r["models"][0]["diagnostics"]["uniformity_p_value"] = 0.4809432718645987
        r["models"][0]["fixed_effects"] = [{"Pr(>|t|)": 1.026396835e-49}]
        if config["mode"] == "final":
            r["anova"][0]["p_value"] = 1.026396835e-49
            r["pairwise"][0]["p.value"] = 0.9583712345678912
        (directory / "result.json").write_text(json.dumps(r))
        return r
    screen(w, rid, precise)
    approve(w, rid, 3)
    Worker(w.directory, precise).run_once()
    approve(w, rid, 4)
    before = w.get(rid)
    package = zipfile.ZipFile(io.BytesIO(w.export(rid, before["revision_hash"])))
    assert json.loads(package.read("results.json")) == before["final_result"]
    assert json.loads(package.read("screening.json")) == before["screening"]
    assert pl.read_csv(io.BytesIO(package.read("anova.csv")))["p_value"][0] == 1.026396835e-49
    assert pl.read_csv(io.BytesIO(package.read("pairwise.csv")))["p.value"][0] == 0.9583712345678912
    assert "<0.0001" in package.read("anova-report.csv").decode()
    assert "0.9583712345678912" in package.read("pairwise-report.csv").decode()
    assert w.get(rid) == before


def test_proceed_keeps_warnings_without_identity_or_rationale(workflow):
    w = workflow; rid = create(w)
    screen(w, rid, fake_execute(warning=True))
    approve(w, rid, 3)
    Worker(w.directory, fake_execute()).run_once()
    approve(w, rid, 4)
    assert w.get(rid)["provisional"]
    records = sorted(w.records("workflow_approvals", rid), key=lambda r: r["gate"])
    assert all(r["reviewer"] == "" for r in records)
    assert "dispersion" in records[2]["rationale"]
    assert "Earlier diagnostic limitations" in records[3]["rationale"]


@pytest.mark.parametrize("stage", ["screen", "final"])
def test_invalid_fit_cannot_be_approved(workflow, stage):
    w = workflow; rid = create(w)
    screen(w, rid, fake_execute(invalid_screen=stage == "screen"))
    if stage == "final":
        approve(w, rid, 3)
        Worker(w.directory, fake_execute(invalid_final=True)).run_once()
    assert w.get(rid)["status"] == "blocked"
    with pytest.raises(ValueError, match="locked"):
        approve(w, rid, 3 if stage == "screen" else 4, "This reason must not bypass numerical validity.")
    with pytest.raises(ValueError):
        w.retry(rid, w.get(rid)["revision_hash"])


def test_revision_invalidates_only_downstream_approvals(workflow):
    w = workflow; old = create(w); screen(w, old)
    new = create(w, old, seed=99)
    assert w.get(old)["status"] == "superseded"
    assert w.get(new)["status"] == "plan_review"
    assert [a["gate"] for a in w.records("workflow_approvals", new)] == [1]
    with pytest.raises(ValueError):
        approve(w, old, 3)
    changed = create(w, new, missing="drop")
    assert w.get(changed)["status"] == "data_review"
    assert not w.records("workflow_approvals", changed)


def test_changed_evidence_and_stale_hash_block_approval(workflow, monkeypatch):
    w = workflow; rid = create(w)
    with pytest.raises(ValueError, match="Stale"):
        w.approve(rid, 1, "outdated", "Reviewer")
    screen(w, rid)
    checkpoint = Path(w.checkpoint(rid)); checkpoint.write_bytes(b"modified")
    with pytest.raises(ValueError, match="Evidence changed"):
        approve(w, rid, 3)
    monkeypatch.setattr(engine, "engine_identity", lambda: "engine-v2")
    with pytest.raises(ValueError, match="engine changed"):
        approve(w, rid, 3)


def test_queued_engine_change_blocks_worker(workflow, monkeypatch):
    w = workflow; rid = create(w); approve(w, rid, 1); approve(w, rid, 2)
    monkeypatch.setattr(engine, "engine_identity", lambda: "engine-v2")
    assert w.claim() is None
    assert w.get(rid)["status"] == "blocked"


def test_cancel_late_results_recovery_and_retry(workflow):
    w = workflow; rid = create(w); approve(w, rid, 1); approve(w, rid, 2)
    row, attempt, stage, folder = w.claim()
    w.cancel(rid)
    with pytest.raises(ValueError, match="active process"):
        w.retry(rid, row["revision_hash"])
    r = fake_execute()(None, {"mode": "screen"}, folder, lambda *x: None, lambda: False)
    w.finish(rid, attempt, stage, r, folder)
    assert w.get(rid)["status"] == "cancelled"
    assert w.get(rid)["screening"] is None
    w.retry(rid, row["revision_hash"])
    w.claim()
    w.recover()
    assert w.get(rid)["status"] == "interrupted"
    w.retry(rid, row["revision_hash"])
    Worker(w.directory, fake_execute()).run_once()
    assert w.get(rid)["status"] == "model_review"


def test_revision_rejects_late_worker_output(workflow):
    w = workflow; old = create(w); approve(w, old, 1); approve(w, old, 2)
    _, attempt, stage, folder = w.claim()
    new = create(w, old, seed=100)
    r = fake_execute()(None, {"mode": "screen"}, folder, lambda *x: None, lambda: False)
    w.finish(old, attempt, stage, r, folder)
    assert w.get(old)["status"] == "superseded"
    assert w.get(old)["screening"] is None
    assert w.get(new)["status"] == "plan_review"


def test_process_events_timeout_and_cancel(tmp_path):
    events = []
    command = [sys.executable, "-c", 'print(\'LMM_EVENT {"event":"fit_started","detail":"example"}\', flush=True)']
    engine.execute_process(command, tmp_path, on_event=lambda *x: events.append(x), cancelled=lambda: False, timeout=5)
    assert events == [("fit_started", "example")]
    command = [sys.executable, "-c", "import time; time.sleep(10)"]
    with pytest.raises(TimeoutError):
        engine.execute_process(command, tmp_path, on_event=lambda *x: None, cancelled=lambda: False, timeout=.2)
    with pytest.raises(engine.AnalysisCancelled):
        engine.execute_process(command, tmp_path, on_event=lambda *x: None, cancelled=lambda: True, timeout=5)
    command = [sys.executable, "-c", "import time,sys; sys.stdout.write('partial line'); sys.stdout.flush(); time.sleep(10)"]
    with pytest.raises(TimeoutError):
        engine.execute_process(command, tmp_path, on_event=lambda *x: None, cancelled=lambda: False, timeout=.2)


@pytest.mark.parametrize("with_warnings", [False, True])
def test_ui_create_and_gate_enforcement(workflow, monkeypatch, with_warnings):
    import streamlit
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv("DATA_STORE", str(workflow.directory))
    monkeypatch.setenv("LMM_DISABLE_WORKER", "1")
    uploaded = io.BytesIO(Path("examples/protocol3-continuous.csv").read_bytes()); uploaded.name = "continuous.csv"
    monkeypatch.setattr(streamlit, "file_uploader", lambda *a, **kw: uploaded)
    app = AppTest.from_file(Path("app.py").resolve()).run(timeout=30)
    assert not app.exception
    assert workflow.list_runs().is_empty()
    next(b for b in app.button if b.label == "Upload and start").click().run(timeout=30)
    assert not app.exception
    assert not app.text_input and not app.text_area and not app.checkbox
    row = workflow.list_runs().to_dicts()[0]
    assert row["status"] == "screening_queued"
    rid = row["run_id"]
    assert {a["gate"] for a in workflow.records("workflow_approvals", rid)} == {1, 2}
    assert not app.get("download_button")
    Worker(workflow.directory, fake_execute(warning=with_warnings)).run_once()
    app.run(timeout=30)
    assert not app.exception
    for gate, label in [(3, "Proceed to final inference"), (4, "Proceed to export")]:
        assert not app.text_input and not app.text_area and not app.checkbox
        button = next(b for b in app.button if b.label == label)
        assert not button.disabled
        button.click().run(timeout=30)
        assert not app.exception
        if gate < 4:
            Worker(workflow.directory, fake_execute(warning=with_warnings)).run_once()
            app.run(timeout=30)
            assert not app.exception
            assert not app.get("download_button")
    assert workflow.get(rid)["status"] == "approved"
    assert app.get("download_button")
    p_tables = [table.value for table in app.dataframe if "p_value" in table.value.columns]
    assert any("0.01" in table["p_value"].tolist() for table in p_tables)
    assert any("Full stored precision" in caption.value for caption in app.caption)


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("Rscript") is None, reason="R is not installed")
@pytest.mark.parametrize("outcome", ["continuous", "discrete"])
def test_real_staged_approval_checkpoint_and_export(tmp_path, outcome):
    w = Workflow(tmp_path)
    if outcome == "continuous":
        rid = create(w, timeout=120)
    else:
        from protocol3_data import dataset, prepared
        raw=dataset("NegBinomial_GLMM")
        config=dict(subject="mouse",treatment="tx",response="intensity",section="section",fov="fov",outcome="discrete",missing="error",simulations=250,seed=42,timeout=180)
        rid=w.create(raw.write_csv().encode(),"counts.csv",raw,prepared("NegBinomial_GLMM"),config)
    screen(w, rid, engine.run_stage)
    assert w.get(rid)["status"] == "model_review", w.get(rid)["error"]
    assert not w.get(rid)["final_result"]
    assert not w.get(rid)["screening"].get("anova")
    assert Path(w.checkpoint(rid)).exists()
    approve(w, rid, 3, "Reviewed all candidate diagnostics and experimental design.")
    Worker(tmp_path, engine.run_stage).run_once()
    assert w.get(rid)["status"] == "results_review", w.get(rid)["error"]
    final = w.get(rid)["final_result"]
    assert final["models"][-1]["estimation_method"] == ("REML" if outcome == "continuous" else "ML")
    if outcome == "discrete":
        assert final["selected_family"] == "NegBinomial_GLMM"
        assert final["pairwise_scale"] == "response ratios"
    approve(w, rid, 4, "Reviewed final diagnostic plots, effect scales and limitations.")
    bundle = zipfile.ZipFile(io.BytesIO(w.export(rid, w.get(rid)["revision_hash"])))
    assert any(name.endswith('.png') for name in bundle.namelist())
    assert any(e["event"] == "inference_completed" for e in w.records("workflow_events", rid))


@pytest.mark.parametrize("name", ["original.bin", "raw.parquet", "processed.parquet"])
def test_changed_data_snapshot_rejects_approval(workflow, name):
    rid = create(workflow)
    row = workflow.get(rid)
    (workflow.directory / "uploads" / row["upload_id"] / name).write_bytes(b"changed")
    with pytest.raises(ValueError, match="data snapshot changed"):
        approve(workflow, rid, 1)


@pytest.mark.parametrize("table,key", [("anova", "statistic"), ("emmeans", "emmean"), ("pairwise", "p.value")])
def test_nonestimable_inference_blocks_export(workflow, table, key):
    rid = create(workflow); screen(workflow, rid); approve(workflow, rid, 3)
    def broken(frame, config, directory, **kwargs):
        r = fake_execute()(frame, config, directory, **kwargs)
        r[table][0][key] = None
        return r
    Worker(workflow.directory, broken).run_once()
    assert workflow.get(rid)["status"] == "blocked"
    with pytest.raises(ValueError):
        approve(workflow, rid, 4)


def test_background_worker_is_exclusive_and_cancellable(workflow):
    rid = create(workflow); approve(workflow, rid, 1); approve(workflow, rid, 2)
    started = threading.Event()
    def slow(frame, config, directory, on_event, cancelled):
        started.set()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if cancelled():
                raise engine.AnalysisCancelled("Stopped test worker")
            time.sleep(.02)
        raise TimeoutError("Test did not cancel")
    worker = Worker(workflow.directory, slow).start()
    try:
        assert started.wait(3)
        second = Worker(workflow.directory).start()
        assert second.thread is None
        assert "already active" in second.error
        workflow.cancel(rid)
    finally:
        worker.stop()
    assert not worker.thread.is_alive()
    assert workflow.get(rid)["status"] == "cancelled"
    assert workflow.records("workflow_attempts", rid)[0]["status"] == "cancelled"
    replacement = Worker(workflow.directory).start()
    try:
        assert replacement.error is None
    finally:
        replacement.stop()


def test_heartbeat_signals_cancellation_and_updates_timestamp(workflow):
    w = workflow; rid = create(w); approve(w, rid, 1); approve(w, rid, 2)
    row, attempt, stage, folder = w.claim()
    assert not w.heartbeat(rid, attempt)
    with w.connect() as con:
        ts = con.execute("SELECT heartbeat_at FROM workflow_attempts WHERE attempt_id=?", [attempt]).fetchone()[0]
        assert ts is not None
    w.cancel(rid)
    assert w.heartbeat(rid, attempt)
    assert w.heartbeat(rid, "nonexistent-attempt")
