"""Publication figures consume immutable results; this module never fits a model."""
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
from uuid import uuid4
import polars as pl
from pipeline.reporting import format_p_value
from pipeline.workflow import digest as checksum

ROOT = Path(__file__).resolve().parents[1]
PALETTE = ['#1F6FB4', '#E03A32']


def build_spec(frame, result, settings):
    """Validate scale/order/limits and derive only descriptive animal means."""
    levels = result['condition_levels']
    order = settings.get('order', levels)
    if len(order) != len(levels) or set(order) != set(levels):
        raise ValueError('Figure order must contain every condition exactly once.')
    labels = settings.get('labels', dict(zip(levels, levels)))
    colors = settings.get('colors', dict(zip(levels, PALETTE * (len(levels)//len(PALETTE)+1))))
    if any(not str(labels.get(k, '')).strip() for k in levels):
        raise ValueError('Every condition needs a displayed label.')
    if any(not re.fullmatch(r'#[0-9a-fA-F]{6}', colors.get(k, '')) for k in levels):
        raise ValueError('Use six-digit hexadecimal colors.')
    means = frame.group_by('Animal', 'Condition').agg(pl.col('Response').mean()).sort('Condition', 'Animal').to_dicts()
    emms = result['emmeans']
    if {m['Condition'] for m in emms} != set(levels):
        raise ValueError('Persisted EMMs do not match the conditions.')
    extent = frame['Response'].to_list() + [m['estimate'] + sign*m['SE'] for m in emms for sign in (-1, 1)]
    if not all(math.isfinite(v) for v in extent):
        raise ValueError('Figure estimates and standard errors must be finite.')
    top, bottom = max(extent), min(0, min(extent))
    ymax = settings.get('ymax')
    if ymax is not None and (not math.isfinite(ymax) or ymax < top):
        raise ValueError(f'Y-axis maximum would hide data or error bars (maximum {top}).')
    brackets = []
    def p_label(value):
        text = format_p_value(value)
        if text in {'Invalid', '—'}:
            return 'p = ' + text
        rounded = f'{float(value):.2f}'
        return 'p < 0.01' if rounded == '0.00' else 'p = ' + rounded
    if len(levels) == 2:
        brackets.append(dict(group1=levels[0], group2=levels[1], label=p_label(result['primary_test']['p_value'])))
    else:
        expected = {frozenset((a,b)) for i,a in enumerate(levels) for b in levels[i+1:]}
        actual = [frozenset((p['group1'],p['group2'])) for p in result['pairwise']]
        if len(actual) != len(expected) or set(actual) != expected:
            raise ValueError('Every adjusted pairwise comparison is required for this figure.')
        for pair in result['pairwise']:
            if pair.get('adjustment') != 'tukey':
                raise ValueError('Figure brackets require persisted Tukey-adjusted comparisons.')
            brackets.append(dict(group1=pair['group1'],group2=pair['group2'], label=p_label(pair['p.value'])))
    omitted = [k for k in levels if frame.filter(pl.col('Condition') == k)['Response'].n_unique() < 2]
    longest = max(len(line) for v in labels.values() for line in str(v).split('\n'))
    width = max(len(settings.get("x_title", "Condition"))*.08, 3.6, len(levels)*1.4, longest*.09, max(len(b['label']) for b in brackets)*.065)
    height = max(max(len(v) for v in settings.get("y_title", "Response").split("\n"))*.08, 3.6, 3.3 + len(brackets)*.28 + max(str(v).count('\n') for v in labels.values())*.18)
    return dict(order=order, labels=labels, colors=colors, x_title=settings.get('x_title','Condition'),
                y_title=settings.get('y_title','Response'), ymax=ymax, bottom=bottom, top=top,
                animal_means=means, emmeans=emms, brackets=brackets,
                omnibus=p_label(result['primary_test']['p_value']), omitted_violins=omitted,
                width=width,height=height)


def versions(store, run_id):
    with store.connect() as con:
        rows = con.execute('SELECT figure_id,settings,manifest,directory,created_at FROM workflow_figures WHERE run_id=? ORDER BY created_at DESC', [run_id]).fetchall()
    return [dict(figure_id=r[0], settings=json.loads(r[1]), manifest=json.loads(r[2]), directory=r[3], created_at=str(r[4])) for r in rows]


def _render(store, row, settings):
    if row['status'] not in {'results_review','approved'} or row['final_result'].get('status') != 'completed':
        raise ValueError('Complete final inference before generating a figure.')
    with store.connect() as con:
        store._verify_artifacts(con,row['run_id'])
    source = store.directory/'uploads'/row['upload_id']/'processed.parquet'
    if hashlib.sha256(source.read_bytes()).hexdigest() != row['config']['processed_sha256']:
        raise ValueError('The retained data snapshot changed.')
    frame=pl.read_parquet(source)
    spec=build_spec(frame,row['final_result'],settings)
    figure_id=str(uuid4())
    directory=store.directory/'figures'/row['run_id']/figure_id
    directory.mkdir(parents=True)
    (directory/'spec.json').write_text(json.dumps(spec,indent=2))
    frame.select('Animal','Condition','Response').write_csv(directory/'observations.csv')
    process=subprocess.run([shutil.which('Rscript') or 'Rscript',str(ROOT/'r/figure.R'),str(directory)],capture_output=True,text=True,timeout=120)
    (directory/'renderer.log').write_text(process.stderr)
    if process.returncode:
        raise ValueError('Figure rendering failed; retry after correcting settings. '+process.stderr[-2000:])
    files={name:hashlib.sha256((directory/name).read_bytes()).hexdigest() for name in ('figure.png','figure.pdf','spec.json','observations.csv')}
    manifest=dict(created_at=datetime.now(timezone.utc).isoformat(), figure_id=figure_id, run_id=row['run_id'], revision_hash=row['revision_hash'],
                  result_sha256=checksum(row['final_result']),settings=settings,
                  renderer_sha256=hashlib.sha256((ROOT/'r/figure.R').read_bytes()+(ROOT/'pipeline/figures.py').read_bytes()).hexdigest(),
                  files=files,omitted_violins=spec['omitted_violins'], layers='FOV violins; animal-condition arithmetic means; final EMM +/- 1 SE', dpi=300)
    (directory/'manifest.json').write_text(json.dumps(manifest,indent=2))
    with store.connect() as con:
        con.execute('INSERT INTO workflow_figures(figure_id,run_id,revision_hash,result_sha256,settings,manifest,directory) VALUES (?,?,?,?,?,?,?)',
                    [figure_id,row['run_id'],row['revision_hash'],manifest['result_sha256'],json.dumps(settings),json.dumps(manifest),str(directory.relative_to(store.directory))])
    return figure_id


def generate(store, row, settings):
    attempt = str(uuid4())
    with store.connect() as con:
        con.execute("INSERT INTO workflow_figure_attempts(attempt_id,run_id,status,settings) VALUES (?,?,'running',?)", [attempt,row['run_id'],json.dumps(settings)])
    try:
        figure = _render(store,row,settings)
    except Exception as exc:
        with store.connect() as con:
            con.execute("UPDATE workflow_figure_attempts SET status='failed',error=? WHERE attempt_id=?", [str(exc),attempt])
        raise
    with store.connect() as con:
        con.execute("UPDATE workflow_figure_attempts SET status='completed' WHERE attempt_id=?", [attempt])
    return figure


def validate_version(store,row,version):
    if version['manifest']['result_sha256'] != checksum(row['final_result']):
        raise ValueError('This figure belongs to different results. Generate a new preview.')
    directory=store.directory/version['directory']
    for name,expected in version['manifest']['files'].items():
        if not (directory/name).is_file() or hashlib.sha256((directory/name).read_bytes()).hexdigest()!=expected:
            raise ValueError('Figure evidence changed or is missing: '+name+'. Generate a new preview.')
    return directory


def figure_builder(store,row,live):
    import streamlit as st
    st.subheader('Publication figure')
    st.caption('Retained FOV distributions, one mean per animal and condition, and final-model EMMs ± 1 SE. Presentation edits preserve statistical approvals.')
    old=versions(store,row['run_id']); selected_id=st.session_state.get(f"figure-selected-{row['run_id']}")
    base=next((v['settings'] for v in old if v['figure_id']==selected_id), old[0]['settings'] if old else {})
    levels=row['final_result']['condition_levels']
    with st.form(f"figure-{row['run_id']}"):
        x=st.text_input('X-axis title',value=base.get('x_title','Condition'))
        y=st.text_input('Y-axis title / units',value=base.get('y_title',row['config']['profile'].get('response_name','Response') + (' ('+row['config']['response_units']+')' if row['config'].get('response_units') else '')))
        order=st.multiselect('Figure group order',levels,default=base.get('order',levels))
        labels={}; colors={}
        for i,level in enumerate(levels):
            c=st.columns([3,1])
            labels[level]=c[0].text_area(f'Displayed group label: {level}',value=base.get('labels',{}).get(level,level),height=68)
            colors[level]=c[1].color_picker(f'Color: {level}',value=base.get('colors',{}).get(level,PALETTE[i%len(PALETTE)]))
        limit=st.text_input('Optional y-axis maximum',value='' if base.get('ymax') is None else str(base['ymax']))
        submitted=st.form_submit_button('Generate preview',disabled=not live or row['status'] not in {'results_review','approved'})
    if submitted:
        try:
            settings=dict(x_title=x,y_title=y,order=order,labels=labels,colors=colors,ymax=float(limit) if limit.strip() else None)
            with st.spinner('Rendering publication figure…'):
                figure_id=generate(store,row,settings)
            st.session_state[f"figure-selected-{row['run_id']}"]=figure_id
            st.session_state.pop(f"figure-error-{row['run_id']}",None)
            old=versions(store,row['run_id'])
        except (ValueError,OSError,subprocess.SubprocessError) as exc:
            st.session_state[f"figure-error-{row['run_id']}"]=str(exc)
    if st.session_state.get(f"figure-error-{row['run_id']}"):
        st.error(st.session_state[f"figure-error-{row['run_id']}"])
        st.caption('No new preview was saved. Earlier versions below retain their original settings; use Generate preview to retry.')
    with store.connect() as con:
        last=con.execute("SELECT status,error FROM workflow_figure_attempts WHERE run_id=? ORDER BY created_at DESC LIMIT 1",[row['run_id']]).fetchone()
    if last and last[0] != 'completed' and not st.session_state.get(f"figure-error-{row['run_id']}"):
        st.warning('The last figure attempt did not complete. '+(last[1] or 'It may have been interrupted.'))
        st.caption('Earlier versions retain their original settings. Use Generate preview to retry.')
    if old:
        selected=st.selectbox('Saved figure version',[v['figure_id'] for v in old],key=f"figure-selected-{row['run_id']}",format_func=lambda id:next(v['created_at'] for v in old if v['figure_id']==id))
        v=next(v for v in old if v['figure_id']==selected)
        try:
            directory=validate_version(store,row,v)
        except ValueError as exc:
            st.error(str(exc)); return
        st.image(str(directory/'figure.png'),width='content')
        if v['manifest']['omitted_violins']:
            st.info('Insufficient variation for violins: '+', '.join(v['manifest']['omitted_violins']))
        if row['status']=='approved':
            for name,mime in [('figure.png','image/png'),('figure.pdf','application/pdf')]:
                st.download_button('Download '+name,(directory/name).read_bytes(),file_name=name,mime=mime)
