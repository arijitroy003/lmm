from pathlib import Path
from io import BytesIO
import streamlit as st
from streamlit.testing.v1 import AppTest
from pipeline.intake_ui import suggest_columns, start_screening
from pipeline.review_ui import stage_state
from test_workflow import environment, workflow, create


def test_mapping_suggestions_require_unique_named_roles():
    columns = ['animal_id', 'section', 'fov', 'condition', 'response']
    result = suggest_columns(columns)
    assert all(result[r] for r in ('subject', 'section', 'fov', 'treatment', 'response'))
    assert suggest_columns(columns + ['mouse'])['subject'] is None
    assert suggest_columns(['a', 'b', 'c', 'd', 'e'])['section'] is None
    assert suggest_columns(columns + ['mouse'], {'subject': 'mouse'})['subject'] == 'mouse'
    assert suggest_columns(columns, {'subject': 'not_present'})['subject'] == 'animal_id'


def test_start_records_initial_gates_only_and_is_safe_on_repeat(workflow):
    rid = create(workflow)
    start_screening(workflow, rid)
    start_screening(workflow, rid)
    row = workflow.get(rid)
    approvals = workflow.records('workflow_approvals', rid)
    assert row['status'] == 'screening_queued'
    assert sorted(a['gate'] for a in approvals) == [1, 2]
    assert all('Upload and start selected' in a['rationale'] for a in approvals)
    position, complete, items = stage_state(row, approvals, [])
    assert (position, complete) == (2, 2)
    assert not items[3]['available'] and not items[5]['available']
    assert not workflow.records('workflow_attempts', rid)


def test_start_preserves_carried_data_approval(workflow):
    parent = create(workflow)
    workflow.approve(parent, 1, workflow.get(parent)['revision_hash'])
    rid = create(workflow, parent=parent)
    before = workflow.records('workflow_approvals', rid)
    start_screening(workflow, rid)
    after = workflow.records('workflow_approvals', rid)
    assert len(after) == 2
    assert next(a for a in after if a['gate'] == 1) == before[0]
    assert workflow.get(rid)['status'] == 'screening_queued'


def app_with_upload(workflow, monkeypatch, content):
    upload = BytesIO(content); upload.name = 'test.csv'
    monkeypatch.setattr(st, 'file_uploader', lambda *a, **kw: upload)
    monkeypatch.setenv('DATA_STORE', str(workflow.directory))
    monkeypatch.setenv('LMM_DISABLE_WORKER', '1')
    app = AppTest.from_file(Path('app.py').resolve()).run(timeout=30)
    assert not app.exception
    return app


def test_upload_start_ui_queues_without_extra_proceed(workflow, monkeypatch):
    app = app_with_upload(workflow, monkeypatch, Path('examples/protocol3-continuous.csv').read_bytes())
    assert workflow.list_runs().is_empty()  # upload/render is not authorization
    start = next(b for b in app.button if b.label == 'Upload and start')
    assert not start.disabled
    assert any('Starting plan:' in m.value for m in app.markdown)
    assert not any(b.label.startswith('Proceed') for b in app.button)
    start.click().run(timeout=30)
    assert not app.exception
    row = workflow.get(app.query_params['run'])
    assert row['status'] == 'screening_queued'
    assert {a['gate'] for a in workflow.records('workflow_approvals', row['run_id'])} == {1, 2}
    assert app.session_state[f"guided-view-{row['run_id']}"] == 2
    assert app.button(key=f"navigate-{row['run_id']}-3").disabled


def test_missing_mapping_never_guesses_by_position(workflow, monkeypatch):
    content = Path('examples/protocol3-continuous.csv').read_bytes().replace(b'section', b'unknown_identifier', 1)
    app = app_with_upload(workflow, monkeypatch, content)
    assert next(b for b in app.button if b.label == 'Upload and start').disabled
    assert any('Choose the missing column mappings' in i.value for i in app.info)
    assert workflow.list_runs().is_empty()


def test_invalid_hierarchy_blocks_start_with_actionable_message(workflow, monkeypatch):
    import polars as pl
    raw = pl.read_csv('examples/protocol3-continuous.csv')
    section = next(c for c in raw.columns if c.lower() == 'section')
    raw = raw.with_columns(pl.int_range(0, pl.len()).alias(section))
    app = app_with_upload(workflow, monkeypatch, raw.write_csv().encode())
    assert next(b for b in app.button if b.label == 'Upload and start').disabled
    assert any('same physical section' in e.value for e in app.error)
    assert workflow.list_runs().is_empty()
