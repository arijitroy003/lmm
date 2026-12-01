"""Protocol 3 contracts and regressions across the existing guided workflow."""
import copy
import io
import json
from pathlib import Path
import shutil
import subprocess
import zipfile
import polars as pl
import pytest
from pipeline.preprocessing import prepare
from pipeline.workflow import Workflow, assessment, eligible_families
from pipeline.worker import Worker
from pipeline.figures import build_spec, generate, versions
from pipeline.review_ui import stage_state
from test_workflow import environment, workflow, create, approve, screen, fake_execute
from protocol3_data import dataset, prepared


def prep(raw, **kwargs):
    return prepare(raw,'mouse','tx','intensity',section='section',fov='fov',**kwargs)


def test_required_hierarchy_and_exclusion_decisions():
    raw=dataset().head(32)
    with pytest.raises(ValueError,match='Section and FOV'):
        prepare(raw,'mouse','tx','intensity')
    raw=dataset().with_columns(pl.when(pl.int_range(pl.len())==0).then(None).otherwise(pl.col('section')).alias('section'))
    with pytest.raises(ValueError,match='1 rows'): prep(raw)
    p=prep(raw,missing='drop')
    assert p.exclusions[0]['SourceRow']==2
    assert 2 not in p.frame['SourceRow'].to_list()
    assert p.profile['dropped_rows']==1
    assert p.profile['sections']==90
    assert p.profile['design']=='within animals'
    assert all(x['animals']==30 for x in p.profile['animals_per_condition'])
    with pytest.raises(ValueError,match='Duplicate'):
        prep(pl.concat([raw.drop_nulls(),raw.drop_nulls().head(1)]))


def test_bounded_scale_and_denominators():
    raw=dataset('Beta_GLMM')
    assert prep(raw,outcome='continuous').profile['outcome_type']=='continuous'
    assert prep(raw,scale='proportion').profile['outcome_type']=='bounded'
    percent=prep(raw.with_columns(pl.col('intensity')*100),scale='percent')
    assert percent.frame['ModelResponse'].to_list()==pytest.approx(raw['intensity'].to_list())
    bad=raw.with_columns(pl.when(pl.int_range(pl.len())==0).then(1.1).otherwise(pl.col('intensity')).alias('intensity'))
    with pytest.raises(ValueError,match='bounds'): prep(bad,scale='proportion')
    assert prep(bad,scale='proportion',missing='drop').profile['dropped_rows']==1
    counts=dataset('BetaBinomial_GLMM')
    p=prep(counts,successes='successes',trials='trials')
    assert p.profile['outcome_type']=='binomial_counts'
    assert p.frame['Response'].to_list()==pytest.approx((counts['successes']/counts['trials']).to_list())
    assert counts['trials'].n_unique()>1
    for field,value in [('trials',0),('trials',2.5),('successes',-1),('successes',10000)]:
        broken=counts.with_columns(pl.when(pl.int_range(pl.len())==0).then(value).otherwise(pl.col(field)).alias(field))
        with pytest.raises(ValueError,match='denominators'): prep(broken,successes='successes',trials='trials')
        assert prep(broken,successes='successes',trials='trials',missing='drop').profile['dropped_rows']==1


@pytest.mark.parametrize('field',['section','fov','trials','scale','condition_labels'])
def test_mapping_changes_reset_data_approval(workflow,field):
    w=workflow; raw=dataset('BetaBinomial_GLMM')
    raw=raw.with_columns(pl.col('section').alias('section2'),pl.col('fov').alias('fov2'),pl.col('trials').alias('trials2'))
    config=dict(subject='mouse',treatment='tx',response='intensity',section='section',fov='fov',successes='successes',trials='trials',scale='proportion',missing='error',outcome='continuous')
    def add(parent=None):
        p=prepare(raw,config['subject'],config['treatment'],config['response'],config['outcome'],section=config['section'],fov=config['fov'],scale=config['scale'],successes=config['successes'],trials=config['trials'],condition_labels=config.get('condition_labels'))
        return w.create(raw.write_csv().encode(),'counts.csv',raw,p,config,parent)
    old=add(); approve(w,old,1)
    config[field]={'section':'section2','fov':'fov2','trials':'trials2','scale':'percent','condition_labels':{'C1':'Night','C2':'Day'}}[field]
    new=add(old)
    assert w.get(new)['status']=='data_review'
    assert w.get(new)['data_hash']!=w.get(old)['data_hash']


def v3_execute(frame,config,directory,**kwargs):
    mode=config['mode']; base=dict(config,mode='screen' if mode=='refit' else mode)
    r=fake_execute()(frame,base,directory,**kwargs)
    m=r['models'][0]
    candidate=config.get('selected_candidate_id') or config['attempt_id']+':Gaussian_LMM:'+('animal_only' if mode=='refit' else 'nested')
    m.update(candidate_id=candidate,random_structure='animal_only' if mode in {'refit','final'} else 'nested',formula='Response ~ Condition + (1 | Animal)', section_refit_eligible=mode=='screen',section_refit_reason='Negligible section')
    r.update(schema_version=3,selected_candidate_id=candidate,condition_levels=['C1','C2'])
    if mode=='final':
        r.update(primary_test=dict(term='Condition',method='Type III F-test (Satterthwaite)',statistic=10.,df_num=1,df_den=28,p_value=.01),
                 emmeans=[dict(Condition='C1',estimate=20.,emmean=20.,SE=.2),dict(Condition='C2',estimate=22.,emmean=22.,SE=.3)],pairwise=[])
        r['omnibus']=[r['primary_test']];r['anova']=r['omnibus']
    (directory/'result.json').write_text(json.dumps(r))
    return r


def test_refit_exact_checkpoint_failure_retry_and_navigation(workflow):
    w=workflow;rid=create(w);screen(w,rid,v3_execute)
    row=w.get(rid); original=copy.deepcopy(row['screening']); key=original['models'][0]['candidate_id']
    assert row['status']=='blocked'
    w.request_refit(rid,key,row['revision_hash'])
    assert stage_state(w.get(rid),w.records('workflow_approvals',rid),[])[:2]==(3,3)
    assert not stage_state(w.get(rid),w.records('workflow_approvals',rid),[])[2][4]['available']
    claimed=w.claim();w.fail(rid,claimed[1],'refit failure')
    assert w.get(rid)['screening']==original
    w.retry(rid,row['revision_hash']);assert w.get(rid)['status']=='refit_queued'
    Worker(w.directory,v3_execute).run_once()
    row=w.get(rid);assert row['status']=='model_review'
    assert row['screening']['models'][0]==original['models'][0]
    options=eligible_families(row['screening']);assert len(options)==1
    assert w.checkpoint(rid,options[0])!=w.checkpoint(rid,key)
    with pytest.raises(ValueError,match='exact candidate'): w.approve(rid,3,row['revision_hash'],selected_family='Gaussian_LMM')
    w.approve(rid,3,row['revision_hash'],selected_candidate_id=options[0])
    Worker(w.directory,v3_execute).run_once()
    assert w.get(rid)['status']=='results_review'
    approve(w,rid,4)
    archive=zipfile.ZipFile(io.BytesIO(w.export(rid,row['revision_hash'])))
    assert 'emmeans.csv' in archive.namelist() and 'pairwise.csv' not in archive.namelist()


def figure_result(groups=2):
    levels=[f'C{i+1}' for i in range(groups)]
    return dict(condition_levels=levels,primary_test={'p_value':.006812345678901},
        emmeans=[dict(Condition=k,estimate=20.+i,SE=.5) for i,k in enumerate(levels)],
        pairwise=[dict(group1=a,group2=b,adjustment='tukey',**{'p.value':.8 if i else .00001}) for i,a in enumerate(levels) for b in levels[i+1:]])


def test_figure_layers_and_all_brackets():
    p=prepared(groups=4); r=figure_result(4)
    spec=build_spec(p.frame,r,dict(order=['C4','C2','C1','C3'],labels={'C1':'Night\nrest','C2':'Day','C3':'Dusk','C4':'Dawn'}))
    assert len(spec['brackets'])==6
    assert any(x['label']=='p = 0.80' for x in spec['brackets'])
    assert any(x['label']=='p < 0.01' for x in spec['brackets'])
    assert len(spec['animal_means'])==120
    a=spec['animal_means'][0]
    assert a['Response']==pytest.approx(p.frame.filter((pl.col('Animal')==a['Animal'])&(pl.col('Condition')==a['Condition']))['Response'].mean())
    assert spec['emmeans']==r['emmeans']
    assert spec['width']>=3.6 and spec['height']>=3.6
    with pytest.raises(ValueError,match='hide'):build_spec(p.frame,r,dict(ymax=1))
    with pytest.raises(ValueError,match='every condition'):build_spec(p.frame,r,dict(order=['C1']))
    r['pairwise'].pop()
    with pytest.raises(ValueError,match='Every adjusted'):build_spec(p.frame,r,{})
    spec=build_spec(prepared().frame,figure_result(),{})
    assert len(spec['brackets'])==1 and spec['brackets'][0]['label']=='p = 0.01'


@pytest.mark.parametrize('value,label', [
    (.7721748961996916, 'p = 0.77'), (.0068, 'p = 0.01'),
    (.0049, 'p < 0.01'), (.00001, 'p < 0.01'),
    (0, 'p < 0.01'), (1, 'p = 1.00'), (.1, 'p = 0.10'),
])
def test_figure_p_labels_round_without_changing_results(value, label):
    result=figure_result()
    result['primary_test']['p_value']=value
    spec=build_spec(prepared().frame,result,{})
    assert spec['brackets'][0]['label']==label
    assert spec['omnibus']==label
    assert result['primary_test']['p_value']==value


@pytest.mark.integration
@pytest.mark.skipif(shutil.which('Rscript') is None,reason='R unavailable')
@pytest.mark.parametrize('family',['Beta_GLMM','OrderedBeta_GLMM','BetaBinomial_GLMM'])
def test_bounded_families_real_r(family):
    from pipeline.engine import run_models
    p=prepared(family)
    r=run_models(p,simulations=250,selected_family=family,timeout=240)
    assert r['status']=='completed',r
    assert r['primary_test']['method']=='Likelihood ratio test'
    assert not r['pairwise']
    assert all(0<=m['estimate']<=1 for m in r['emmeans'])


@pytest.mark.integration
@pytest.mark.skipif(shutil.which('Rscript') is None,reason='R unavailable')
def test_figure_versioning_keeps_approvals_and_exports(workflow):
    w=workflow;rid=create(w);screen(w,rid,v3_execute)
    row=w.get(rid);w.request_refit(rid,row['screening']['selected_candidate_id'],row['revision_hash']);Worker(w.directory,v3_execute).run_once()
    row=w.get(rid);w.approve(rid,3,row['revision_hash'],selected_candidate_id=eligible_families(row['screening'])[0]);Worker(w.directory,v3_execute).run_once();approve(w,rid,4)
    row=w.get(rid);before=w.records('workflow_approvals',rid)
    first=generate(w,row,{'y_title':'Myelin wrapping (%)'});second=generate(w,row,{'y_title':'Wrapping','x_title':'Time'})
    assert first!=second and len(versions(w,rid))==2
    assert w.get(rid)==row and w.records('workflow_approvals',rid)==before
    archive=zipfile.ZipFile(io.BytesIO(w.export(rid,row['revision_hash'],second)))
    assert archive.read('publication/figure.png').startswith(b'\x89PNG')
    assert archive.read('publication/figure.pdf').startswith(b'%PDF')
    assert json.loads(archive.read('publication/manifest.json'))['figure_id']==second

@pytest.mark.integration
@pytest.mark.skipif(shutil.which('Rscript') is None,reason='R unavailable')
def test_direct_r_inference_and_bootstrap_reference():
    run=subprocess.run(['Rscript','tests/test_inference.R'],capture_output=True,text=True,timeout=180)
    assert run.returncode==0,run.stdout+run.stderr


@pytest.mark.parametrize('status',['refit_queued','refit_running','failed','cancelled','interrupted'])
def test_refit_state_never_unlocks_final(status):
    row=dict(status=status,screening={'models':[]},final_result=None,pending_operation={'kind':'refit'})
    position,complete,items=stage_state(row,[{'gate':1},{'gate':2}],[{'stage':'refit'}])
    assert position==3 and complete==3
    assert not items[4]['available'] and not items[5]['available']


def test_incomplete_bootstrap_remains_final_execution():
    row=dict(status='failed',screening={'models':[]},final_result={'schema_version':3,'status':'inference_failed','bootstrap':{'status':'incomplete'}})
    position,complete,items=stage_state(row,[{'gate':1},{'gate':2},{'gate':3}],[{'stage':'final'}])
    assert position==4 and complete==4 and not items[5]['available']

@pytest.mark.parametrize('operation',['cancel','restart'])
def test_refit_cancellation_restart_retries_recorded_kind(workflow,operation):
    w=workflow;rid=create(w);screen(w,rid,v3_execute);row=w.get(rid)
    w.request_refit(rid,row['screening']['selected_candidate_id'],row['revision_hash'])
    row,attempt,stage,folder=w.claim()
    assert stage=='refit'
    if operation=='cancel':
        w.cancel(rid);w.fail(rid,attempt,'cancelled',cancelled=True)
    else:w.recover()
    w.retry(rid,row['revision_hash'])
    assert w.get(rid)['status']=='refit_queued'
    Worker(w.directory,v3_execute).run_once()
    assert w.get(rid)['status']=='model_review'
    assert len(w.get(rid)['screening']['models'])==2


def test_primary_alias_and_missing_pairwise_are_validated():
    r=figure_result(4)
    from test_workflow import result
    model=result('final')['models'][0]
    r.update(schema_version=3,status='completed',models=[model],omnibus=[r['primary_test']],anova=[r['primary_test']])
    r['primary_test'].update(method='Likelihood ratio test',statistic=3.,term='Condition')
    for p in r['pairwise']:p['estimate']=1.
    assert not assessment(r,'final')[0]
    r['pairwise'].pop()
    assert 'All Tukey' in ' '.join(assessment(r,'final')[0])


def test_figure_failure_is_persisted(workflow,monkeypatch):
    from pipeline import figures
    rid=create(workflow);row=workflow.get(rid)
    def fail(*args):raise ValueError('Renderer unavailable')
    monkeypatch.setattr(figures,'_render',fail)
    with pytest.raises(ValueError,match='Renderer unavailable'):generate(workflow,row,{})
    with workflow.connect() as con:
        saved=con.execute('SELECT status,error FROM workflow_figure_attempts WHERE run_id=?',[rid]).fetchone()
    assert saved==('failed','Renderer unavailable')
    assert versions(workflow,rid)==[]

@pytest.mark.integration
@pytest.mark.skipif(shutil.which('Rscript') is None,reason='R unavailable')
def test_real_section_refit_preserves_original_and_reml(tmp_path):
    from pipeline import engine
    raw=pl.read_csv('examples/protocol3-negligible-section.csv')
    p=prep(raw,outcome='continuous')
    w=Workflow(tmp_path)
    cfg=dict(subject='mouse',treatment='tx',response='intensity',section='section',fov='fov',outcome='continuous',missing='error',simulations=250,seed=42,timeout=240)
    rid=w.create(raw.write_csv().encode(),'negligible-section.csv',raw,p,cfg)
    screen(w,rid,engine.run_stage);row=w.get(rid)
    original=next(m for m in row['screening']['models'] if m['family']=='Gaussian_LMM')
    assert original['section_refit_eligible']
    variances={v['group']:v['sd'] for v in original['random_effects']}
    assert variances['Section:Animal'] <= 1e-4*variances['Residual'] and variances['Animal']>0
    w.request_refit(rid,original['candidate_id'],row['revision_hash']);Worker(tmp_path).run_once();row=w.get(rid)
    assert row['status']=='model_review',row['error']
    reduced=next(m for m in row['screening']['models'] if m['family']=='Gaussian_LMM' and m['random_structure']=='animal_only')
    assert reduced['candidate_id'] in eligible_families(row['screening'])
    assert next(m for m in row['screening']['models'] if m['candidate_id']==original['candidate_id'])==original
    w.approve(rid,3,row['revision_hash'],selected_candidate_id=reduced['candidate_id']);Worker(tmp_path).run_once();row=w.get(rid)
    assert row['status']=='results_review',row['error']
    final=row['final_result']['models'][-1]
    assert final['estimation_method']=='REML' and final['random_structure']=='animal_only'
    assert final['candidate_id']==reduced['candidate_id']
    assert 'explicit review' in row['final_result']['methods_text']


def test_invalid_hierarchy_and_nan_identifiers():
    raw=dataset().with_columns(pl.col('mouse').cast(pl.Float64))
    bad=raw.with_columns(pl.when(pl.int_range(pl.len())==0).then(float('nan')).otherwise(pl.col('mouse')).alias('mouse'))
    with pytest.raises(ValueError,match='1 rows'):prep(bad)
    assert prep(bad,missing='drop').exclusions[0]['Animal'] is None
    with pytest.raises(ValueError,match='multiple sections'):
        prep(raw.filter(pl.col('section')=='0'))


def test_drop_whole_condition_preserves_retained_recoding():
    raw=dataset(groups=3).with_columns(pl.when(pl.col('tx')=='C3').then(None).otherwise(pl.col('intensity')).alias('intensity'))
    p=prep(raw,missing='drop',condition_labels={'C1':'Night','C2':'Day','C3':'Absent'},condition_order=['Day','Absent','Night'])
    assert p.profile['condition_levels']==['Day','Night']
    assert p.profile['dropped_rows']==360


def test_reference_palette_repeats_blue_red():
    spec=build_spec(prepared(groups=4).frame,figure_result(4),{})
    assert [spec['colors'][f'C{i}'] for i in range(1,5)]==['#1F6FB4','#E03A32','#1F6FB4','#E03A32']


def test_frozen_counts_formula_and_families(workflow):
    raw=dataset('BetaBinomial_GLMM');p=prep(raw,successes='successes',trials='trials')
    rid=workflow.create(raw.write_csv().encode(),'counts.csv',raw,p,dict(subject='mouse',treatment='tx',response=None,section='section',fov='fov',successes='successes',trials='trials'))
    cfg=workflow.get(rid)['config']
    assert cfg['formula']=='cbind(Successes, Trials - Successes) ~ Condition + (1 | Animal/Section)'
    assert cfg['candidate_families']==['BetaBinomial_GLMM']
