"""Navigation must expose saved evidence without granting approval."""
from pathlib import Path
import pytest
from streamlit.testing.v1 import AppTest
from pipeline.review_ui import stage_state, summary_html, facts_html
from pipeline.worker import Worker
from test_workflow import environment, workflow, create, approve, screen, fake_execute


def state(w, rid):
    return stage_state(w.get(rid), w.records("workflow_approvals", rid), w.records("workflow_attempts", rid))


def test_stages_follow_persisted_boundaries(workflow):
    w = workflow; rid = create(w)
    position, complete, items = state(w, rid)
    assert (position, complete) == (0, 0)
    assert [i["index"] for i in items if i["available"]] == [0]
    approve(w, rid, 1)
    assert state(w, rid)[:2] == (1, 1)
    approve(w, rid, 2)
    assert state(w, rid)[2][2]["status"] == "Queued"
    assert not state(w, rid)[2][3]["available"]
    Worker(w.directory, fake_execute()).run_once()
    assert state(w, rid)[:2] == (3, 3)
    approve(w, rid, 3)
    assert state(w, rid)[:2] == (4, 4)
    Worker(w.directory, fake_execute()).run_once()
    assert state(w, rid)[:2] == (5, 5)
    approve(w, rid, 4)
    assert state(w, rid)[1] == 6
    assert all(i["complete"] for i in state(w, rid)[2])


def test_blocked_candidates_leave_final_stages_locked(workflow):
    rid = create(workflow)
    screen(workflow, rid, fake_execute(invalid_screen=True))
    position, complete, items = state(workflow, rid)
    assert (position, complete) == (3, 3)
    assert items[3]["status"] == "Blocked"
    assert not items[4]["available"] and not items[5]["available"]


def test_cancelled_final_remains_at_execution_boundary(workflow):
    rid = create(workflow)
    screen(workflow, rid)
    approve(workflow, rid, 3)
    workflow.cancel(rid)
    position, complete, items = state(workflow, rid)
    assert (position, complete) == (4, 4)
    assert items[4]["status"] == "Cancelled"
    assert not items[5]["available"]


def test_context_escapes_uploaded_text():
    text = '<img src=x onerror="alert(1)">'
    for rendered in (summary_html(text, text, text), facts_html([(text, text)])):
        assert '<img' not in rendered
        assert '&lt;img' in rendered


def test_stage_navigation_is_read_only_and_future_steps_locked(workflow, monkeypatch):
    rid = create(workflow)
    screen(workflow, rid, fake_execute(warning=True))
    monkeypatch.setenv("DATA_STORE", str(workflow.directory))
    monkeypatch.setenv("LMM_DISABLE_WORKER", "1")
    app = AppTest.from_file(Path("app.py").resolve())
    app.query_params["run"] = rid
    app.run(timeout=30)
    assert not app.exception
    initial = workflow.get(rid)
    assert app.button(key=f"navigate-{rid}-4").disabled
    assert app.button(key=f"navigate-{rid}-5").disabled
    app.button(key=f"navigate-{rid}-0").click().run(timeout=30)
    assert not app.exception
    assert any("Review the analysis dataset" in h.value for h in app.subheader)
    assert not any(b.label.startswith("Proceed") for b in app.button)
    assert workflow.get(rid) == initial
    next(b for b in app.button if b.label == "Return to current stage").click().run(timeout=30)
    assert not app.exception
    assert any("Review candidate evidence" in h.value for h in app.subheader)
    next(b for b in app.button if b.label == "Proceed to final inference").click().run(timeout=30)
    assert not app.exception
    assert workflow.get(rid)["status"] == "final_queued"
    assert workflow.get(rid)["provisional"]
    assert app.session_state[f"guided-view-{rid}"] == 4


def test_blocked_revision_shows_actionable_review_without_proceed(workflow, monkeypatch):
    rid = create(workflow)
    screen(workflow, rid, fake_execute(invalid_screen=True))
    monkeypatch.setenv("DATA_STORE", str(workflow.directory))
    monkeypatch.setenv("LMM_DISABLE_WORKER", "1")
    app = AppTest.from_file(Path("app.py").resolve())
    app.query_params["run"] = rid
    app.run(timeout=30)
    assert not app.exception
    assert app.error
    assert not any(b.label.startswith("Proceed") for b in app.button)
    assert any(b.label == "Revise inputs or model settings" for b in app.button)
    assert app.button(key=f"navigate-{rid}-4").disabled


def test_saved_approvals_survive_refresh_and_view_changes(workflow, monkeypatch):
    rid = create(workflow)
    screen(workflow, rid)
    approve(workflow, rid, 3)
    Worker(workflow.directory, fake_execute()).run_once()
    approve(workflow, rid, 4)
    before = workflow.records("workflow_approvals", rid)
    monkeypatch.setenv("DATA_STORE", str(workflow.directory))
    monkeypatch.setenv("LMM_DISABLE_WORKER", "1")
    app = AppTest.from_file(Path("app.py").resolve())
    app.query_params["run"] = rid
    app.run(timeout=30)
    assert app.get("download_button")
    app.button(key=f"navigate-{rid}-1").click().run(timeout=30)
    assert not app.get("download_button")
    assert not any(b.label.startswith("Proceed") for b in app.button)
    refreshed = AppTest.from_file(Path("app.py").resolve())
    refreshed.query_params["run"] = rid
    refreshed.run(timeout=30)
    assert not refreshed.exception
    assert refreshed.get("download_button")
    assert workflow.records("workflow_approvals", rid) == before


def test_incomplete_bootstrap_keeps_evidence_in_final_stage(workflow, monkeypatch):
    from test_protocol3 import v3_execute
    from pipeline.workflow import eligible_families
    w=workflow;rid=create(w);screen(w,rid,v3_execute)
    row=w.get(rid);w.request_refit(rid,row['screening']['selected_candidate_id'],row['revision_hash'])
    Worker(w.directory,v3_execute).run_once();row=w.get(rid)
    w.approve(rid,3,row['revision_hash'],selected_candidate_id=eligible_families(row['screening'])[0])
    def incomplete(*args,**kwargs):
        r=v3_execute(*args,**kwargs)
        r.update(status='inference_failed',inference_error='Bootstrap incomplete at replicate 12: failed null fit',bootstrap={'status':'incomplete','requested':500,'completed':11,'failed':1})
        return r
    Worker(w.directory,incomplete).run_once()
    monkeypatch.setenv('DATA_STORE',str(w.directory));monkeypatch.setenv('LMM_DISABLE_WORKER','1')
    app=AppTest.from_file(Path('app.py').resolve());app.query_params['run']=rid;app.run(timeout=30)
    assert not app.exception
    assert app.session_state[f'guided-view-{rid}']==4
    assert app.button(key=f'navigate-{rid}-5').disabled
    assert any('Bootstrap incomplete at replicate 12' in e.value for e in app.error)
    assert any(e.label=='Saved evidence from the incomplete final fit' for e in app.expander)
    assert not any(b.label.startswith('Proceed') for b in app.button)
    assert any(b.label=='Retry from approved boundary' for b in app.button)
