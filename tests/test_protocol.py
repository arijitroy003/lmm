import copy
import io
import json
import shutil
import subprocess
import zipfile
from pathlib import Path

import polars as pl
import pytest
from pipeline import engine
from pipeline.preprocessing import prepare_legacy as prepare, read_dataset
from pipeline.workflow import Workflow, assessment, eligible_families, with_selection
from pipeline.worker import Worker
from test_workflow import create, approve, screen, fake_execute, result, environment, workflow


def two_models(frame, config, directory, **kwargs):
    r = fake_execute()(frame, config, directory, **kwargs)
    if config["mode"] == "screen":
        other = copy.deepcopy(r["models"][0])
        other.update(family="Gamma_GLMM", selected=False, aic=8.)
        r["models"].append(other)
        r.update(recommended_family="Gaussian_LMM", recommendation_reason="Clean Gaussian preference")
    else:
        family = config["selected_family"]
        r["models"][0].update(family=family, estimation_method="ML" if family != "Gaussian_LMM" else "REML")
        r.update(selected_family=family, approved_family=family, recommended_family="Gaussian_LMM")
    (directory / "result.json").write_text(json.dumps(r))
    return r


def test_data_review_statistics_and_histogram():
    raw = pl.DataFrame({"mouse": ["a", "a", "b", "b", "c", "c"],
                        "tx": ["x", "y"] * 3, "value": [0., 1., 2., 3., 4., 15.]})
    p = prepare(raw, "mouse", "tx", "value", "continuous").profile
    assert p["response_summary"]["median"] == 2.5
    assert p["response_summary"]["minimum"] == 0
    assert p["response_summary"]["maximum"] == 15
    assert p["response_summary"]["q1"] == 1.25
    assert len(p["histogram"]) == 15
    assert sum(b["count"] for b in p["histogram"]) == 6
    assert p["histogram"][-1]["count"] == 1
    assert [r["observations"] for r in p["subject_counts"]] == [2, 2, 2]
    assert [r["observations"] for r in p["treatment_counts"]] == [3, 3]


def test_alternative_selection_persisted_separately_and_exported(workflow):
    w = workflow; rid = create(w); screen(w, rid, two_models)
    original = w.get(rid)["screening"]
    assert eligible_families(original) == ["Gaussian_LMM", "Gamma_GLMM"]
    w.approve(rid, 3, w.get(rid)["revision_hash"], selected_family="Gamma_GLMM")
    assert w.get(rid)["screening"] == original
    assert w.get(rid)["approved_family"] == "Gamma_GLMM"
    Worker(w.directory, two_models).run_once()
    assert w.get(rid)["status"] == "results_review"
    assert w.get(rid)["final_result"]["selected_family"] == "Gamma_GLMM"
    approve(w, rid, 4)
    bundle = zipfile.ZipFile(io.BytesIO(w.export(rid, w.get(rid)["revision_hash"])))
    manifest = json.loads(bundle.read("manifest.json"))
    assert manifest["recommended_family"] == "Gaussian_LMM"
    assert manifest["approved_family"] == "Gamma_GLMM"
    assert "data-review/histogram.csv" in bundle.namelist()
    assert "data-review/subject_counts.csv" in bundle.namelist()
    assert any("approved Gamma_GLMM" in e["detail"] for e in w.records("workflow_events", rid))
    assert all(not a["reviewer"] for a in w.records("workflow_approvals", rid))


@pytest.mark.parametrize("defect", ["unknown", "invalid", "missing_diagnostics", "missing_plot"])
def test_choice_rejected_without_complete_evidence(workflow, defect):
    w = workflow; rid = create(w)
    def broken(*args, **kwargs):
        r = two_models(*args, **kwargs)
        candidate = r["models"][-1]
        if defect == "invalid": candidate["converged"] = False
        if defect == "missing_diagnostics": candidate["diagnostics"]["uniformity_p_value"] = None
        if defect == "missing_plot": candidate["diagnostics"]["residual_plot"] = "absent.png"
        return r
    screen(w, rid, broken)
    family = "Poisson_GLMM" if defect == "unknown" else "Gamma_GLMM"
    with pytest.raises(ValueError):
        w.approve(rid, 3, w.get(rid)["revision_hash"], selected_family=family)
    assert w.get(rid)["approved_family"] is None
    assert w.get(rid)["status"] == "model_review"
    assert len(w.records("workflow_approvals", rid)) == 2


def test_wrong_final_family_blocks_results(workflow):
    w = workflow; rid = create(w); screen(w, rid, two_models)
    w.approve(rid, 3, w.get(rid)["revision_hash"], selected_family="Gamma_GLMM")
    Worker(w.directory, fake_execute()).run_once()
    assert w.get(rid)["status"] == "blocked"
    assert "approved model" in w.get(rid)["error"]


def test_protocol_missing_visuals_blocks_selection():
    r = result()
    r["protocol_version"] = "rg-2026-11-23"
    assert "protocol diagnostic plots" in " ".join(assessment(r, "screening")[0])
    assert eligible_families(r) == []


def test_ui_selects_alternative_with_single_proceed(workflow, monkeypatch):
    from streamlit.testing.v1 import AppTest
    w = workflow; rid = create(w); screen(w, rid, two_models)
    monkeypatch.setenv("DATA_STORE", str(w.directory))
    monkeypatch.setenv("LMM_DISABLE_WORKER", "1")
    app = AppTest.from_file(Path("app.py").resolve())
    app.query_params["run"] = rid
    app.run(timeout=30)
    assert not app.exception
    next(s for s in app.selectbox if s.label == "Model for final inference").select("Gamma_GLMM").run()
    assert not app.text_input and not app.text_area and not app.checkbox
    next(b for b in app.button if b.label == "Proceed to final inference").click().run(timeout=30)
    assert not app.exception
    assert w.get(rid)["approved_family"] == "Gamma_GLMM"
    assert w.get(rid)["status"] == "final_queued"


def test_additive_migration_preserves_old_runs(workflow):
    rid = create(workflow)
    with workflow.connect() as con:
        con.execute("DROP TABLE workflow_model_choices")
    reopened = Workflow(workflow.directory)
    assert reopened.get(rid)["status"] == "data_review"
    assert reopened.get(rid)["approved_family"] is None


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("Rscript") is None, reason="R is not installed")
def test_protocol_recommendation_rules():
    subprocess.run(["Rscript", "tests/test_protocol.R"], check=True, capture_output=True, text=True)


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("Rscript") is None, reason="R is not installed")
@pytest.mark.parametrize("family", ["Gaussian_LMM", "Gamma_GLMM", "Poisson_GLMM", "NegBinomial_GLMM"])
def test_real_approved_family_and_export(tmp_path, family):
    from protocol3_data import dataset, prepared
    raw=dataset(family); p=prepared(family)
    discrete=family in {"Poisson_GLMM", "NegBinomial_GLMM"}
    w=Workflow(tmp_path)
    config=dict(subject="mouse",treatment="tx",response="intensity",section="section",fov="fov",outcome=p.profile["outcome_type"],missing="error",simulations=250,seed=42,timeout=180,additive=family=="Gamma_GLMM")
    rid=w.create(raw.write_csv().encode(),"protocol.csv",raw,p,config)
    screen(w, rid, engine.run_stage)
    screened = w.get(rid)
    assert screened["status"] == "model_review", screened["screening"]
    candidate=next(m["candidate_id"] for m in screened["screening"]["models"] if m["family"]==family)
    assert candidate in eligible_families(screened["screening"]), screened["screening"]
    if discrete:
        assert {m["family"] for m in screened["screening"]["models"]} == {"Poisson_GLMM", "NegBinomial_GLMM"}
    assert all(m["estimation_method"] == "ML" for m in screened["screening"]["models"])
    w.approve(rid, 3, screened["revision_hash"], selected_candidate_id=candidate)
    Worker(tmp_path, engine.run_stage).run_once()
    row = w.get(rid)
    assert row["status"] == "results_review", row["error"]
    final = row["final_result"]
    assert final["selected_family"] == family
    assert final["approved_family"] == family
    assert final["selection_source"] == "reviewer"
    assert final["provenance"]["contrasts"] == ["contr.sum", "contr.poly"]
    assert final["models"][-1]["estimation_method"] == ("REML" if family == "Gaussian_LMM" else "ML")
    assert final["pairwise_scale"] == ("response differences" if family in {"Gaussian_LMM", "Gamma_GLMM"} else "response ratios")
    approve(w, rid, 4)
    bundle = zipfile.ZipFile(io.BytesIO(w.export(rid, row["revision_hash"])))
    assert any(n.endswith("check-model.png") for n in bundle.namelist())
    assert any(n.endswith("response-histogram.png") for n in bundle.namelist())
    assert any(n.startswith("model-summaries/") for n in bundle.namelist())
    assert json.loads(bundle.read("manifest.json"))["approved_family"] == family


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("Rscript") is None, reason="R is not installed")
def test_nonoverdispersed_counts_still_fit_both_candidates():
    import numpy as np
    rng = np.random.default_rng(812)
    rows = []
    for subject in range(40):
        effect = rng.normal(0, .6)
        for tx in ("a", "b"):
            for _ in range(6):
                rows.append((str(subject), tx, float(rng.poisson(np.exp(2 + effect + (.3 if tx == "b" else 0))))))
    raw = pl.DataFrame(rows, schema=["mouse", "tx", "value"], orient="row")
    from protocol3_data import prepared
    result = engine.run_models(prepared("Poisson_GLMM"), simulations=250, timeout=180)
    candidates = [m for m in result["models"] if m["stage"] == "screening"]
    assert {m["family"] for m in candidates} == {"Poisson_GLMM", "NegBinomial_GLMM"}
    poisson = next(m for m in candidates if m["family"] == "Poisson_GLMM")
    assert poisson["diagnostics"]["overdispersion_p_value"] >= .05
    assert result["selected_family"] == "Poisson_GLMM"
