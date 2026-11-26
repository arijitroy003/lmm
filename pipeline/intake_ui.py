"""Upload/start presentation and explicit user-triggered gate transitions.

Column suggestions use names only. This module never changes model selection,
validation, or the statistical engine fingerprint.
"""
import hashlib
import streamlit as st
import polars as pl
from pipeline.preprocessing import prepare
from pipeline.review_ui import facts_html

ALIASES = {
    'subject': {'animal', 'animal_id', 'animal_no', 'mouse', 'mouse_id', 'subject', 'subject_id'},
    'section': {'section', 'section_id', 'section_no', 'section_number'},
    'fov': {'fov', 'fov_id', 'fov_no', 'field_of_view', 'field_of_view_id'},
    'treatment': {'condition', 'treatment', 'tx', 'group', 'day_night_1_0'},
    'response': {'response', 'value', 'measurement', 'intensity', 'wrapping'},
    'successes': {'successes', 'success', 'n_successes'},
    'trials': {'trials', 'n_trials', 'total_trials'},
}
ROLE_LABELS = {'subject': 'Animal', 'section': 'Section', 'fov': 'FOV',
               'treatment': 'Condition', 'response': 'Response',
               'successes': 'Successes', 'trials': 'Trials'}
TYPES = {
    'Continuous measurement': ('continuous', 'unbounded'),
    'Count': ('discrete', 'unbounded'),
    'Percentage (0–100)': ('continuous', 'percent'),
    'Proportion (0–1)': ('continuous', 'proportion'),
    'Successes / trials': ('binomial_counts', 'proportion'),
}


def suggest_columns(columns, base=None):
    """Leave unknown or ambiguous roles empty instead of guessing by position."""
    base = base or {}
    result = {}
    for role, aliases in ALIASES.items():
        matches = [c for c in columns if c in aliases]
        result[role] = base[role] if base.get(role) in columns else matches[0] if len(matches) == 1 else None
    return result


def start_screening(store, run_id):
    """Called only by Start: record both initial decisions, never later ones."""
    row = store.get(run_id)
    for status, gate in [('data_review', 1), ('plan_review', 2)]:
        if row['status'] == status:
            notes = 'Upload and start selected: validated data and displayed model plan accepted.'
            if gate == 1:
                notes += ' Warnings retained: ' + '; '.join(row['config'].get('warnings', []))
            store.approve(run_id, gate, row['revision_hash'], rationale=notes)
            row = store.get(run_id)
    return run_id


def validation_message(message):
    if 'Need repeated FOV observations within sections' in message:
        return ('Each row is currently mapped to a different section. Check the Section column: '
                'FOVs from the same physical section must share a Section ID within each animal. '
                'If your file contains only section averages, upload the original FOV measurements. '
                'The nested model cannot separate section variation from observation variation with this layout.')
    return message


def upload_controls(store, content, filename, raw, parent, evidence_table):
    base = parent['config'] if parent else {}
    # A different upload/revision must not inherit widget selections accidentally.
    scope = hashlib.sha256(content + (parent['run_id'] if parent else '').encode()).hexdigest()[:16]
    key = lambda name: f'intake-{scope}-{name}'
    suggested = suggest_columns(raw.columns, base)
    default_type = ('Successes / trials' if base.get('successes') else
                    'Percentage (0–100)' if base.get('scale') == 'percent' else
                    'Proportion (0–1)' if base.get('scale') == 'proportion' else
                    'Count' if base.get('outcome_type', base.get('outcome')) == 'discrete' else
                    'Continuous measurement')
    response_type = st.selectbox('What does the response measure?', list(TYPES),
                                index=list(TYPES).index(default_type), key=key('type'),
                                help='Choose the scientific meaning of the measurement. Percentages and proportions are never inferred from the numeric range.')
    outcome, scale = TYPES[response_type]
    counts = outcome == 'binomial_counts'
    roles = ['subject', 'section', 'fov', 'treatment'] + (['successes', 'trials'] if counts else ['response'])
    unresolved = any(suggested[r] is None for r in roles)
    mapping = {}
    with st.expander('Column mappings', expanded=unresolved):
        st.caption('Recognized column names are filled in. Resolve blanks or change any mapping here.')
        for role in roles:
            mapping[role] = st.selectbox(ROLE_LABELS[role], raw.columns,
                index=raw.columns.index(suggested[role]) if suggested[role] else None,
                placeholder=f'Choose {ROLE_LABELS[role]} column', key=key(role))
    st.caption(' · '.join(f'{ROLE_LABELS[r]}: {mapping[r] or "choose a column"}' for r in roles))
    config = dict(subject=mapping['subject'], section=mapping['section'], fov=mapping['fov'],
                  treatment=mapping['treatment'], response=mapping.get('response'), outcome=outcome,
                  scale=scale, successes=mapping.get('successes'), trials=mapping.get('trials'))
    with st.expander('Optional settings'):
        config['response_units'] = st.text_input('Response units (optional)', value=base.get('response_units', ''), key=key('units'))
        if counts:
            scale = st.selectbox('Display successes / trials as', ['proportion', 'percent'],
                                 index=int(base.get('scale') == 'percent'), key=key('count-scale'))
            config['scale'] = scale
        config['missing'] = st.selectbox('Missing or invalid rows', ['error', 'drop'],
            index=int(base.get('missing') == 'drop'), key=key('missing'),
            format_func=lambda x: 'Reject and explain' if x == 'error' else 'Drop rows explicitly')
        levels = sorted(raw[mapping['treatment']].cast(pl.String).drop_nulls().str.strip_chars().unique().to_list()) if mapping['treatment'] else []
        default_order = base.get('condition_order') or levels
        config['condition_order'] = st.multiselect('Condition order (select every group)', levels,
            default=[v for v in default_order if v in levels], key=key('order'))
        config['condition_labels'] = {v: st.text_input(f'Condition label: {v}',
            value=base.get('condition_labels', {}).get(v, v), key=key(f'label-{v}')) for v in levels}
        config['simulations'] = int(st.number_input('DHARMa simulations', 250, 10000, int(base.get('simulations', 500)), 250, key=key('simulations')))
        config['seed'] = int(st.number_input('Random seed', 0, 2147483647, int(base.get('seed', 42)), key=key('seed')))
        config['additive'] = st.checkbox('Additive response differences for log-link models', value=base.get('additive', False), key=key('additive'))
        config['timeout'] = int(st.number_input('Timeout per execution stage (seconds)', 10, 7200, int(base.get('timeout', 600)), 10, key=key('timeout')))
        config['bootstrap'] = st.checkbox('Parametric bootstrap for GLMM omnibus inference', value=base.get('bootstrap', False), key=key('bootstrap'))
        config['bootstrap_replicates'] = int(st.number_input('Bootstrap replicates', 500, 10000, int(base.get('bootstrap_replicates', 500)), 500, key=key('replicates')))
        config['bootstrap_timeout'] = int(st.number_input('Bootstrap timeout (seconds)', 10, 86400, int(base.get('bootstrap_timeout', 7200)), 10, key=key('bootstrap-timeout')))
    prepared = None
    if all(mapping.values()):
        try:
            prepared = prepare(raw, config['subject'], config['treatment'], config['response'], outcome, config['missing'],
                section=config['section'], fov=config['fov'], scale=scale, successes=config['successes'], trials=config['trials'],
                condition_labels=config['condition_labels'], condition_order=[config['condition_labels'].get(v, v) for v in config['condition_order']])
        except ValueError as exc:
            st.error(validation_message(str(exc)))
    else:
        st.info('Choose the missing column mappings to continue. Section and FOV must describe the actual sampling hierarchy.')
    if prepared:
        profile = prepared.profile
        st.html(facts_html([('FOV observations', profile['row_count']), ('Animals', profile['subjects']), ('Conditions', profile['treatments'])]))
        st.success(f"Data ready · {profile['sections']} sections · {profile['design']} design")
        for warning in prepared.warnings:
            st.warning(warning)
        if prepared.exclusions:
            with st.expander(f"{len(prepared.exclusions)} excluded rows", expanded=True):
                evidence_table(prepared.exclusions, width='stretch')
        families = {'continuous': 'Gaussian (ML), plus Gamma when all responses are positive',
                    'discrete': 'Poisson and negative binomial',
                    'bounded': 'Gaussian and beta (ordered beta when endpoints occur)',
                    'binomial_counts': 'Beta-binomial'}[profile['outcome_type']]
        st.write(f"**Starting plan:** {families}; Condition as the fixed effect, with Section nested within Animal.")
        st.caption(f"{response_type} · scale: {scale} · {config['simulations']} diagnostic simulations · seed {config['seed']} · "
                   f"bootstrap {'enabled (' + str(config['bootstrap_replicates']) + ' replicates)' if config['bootstrap'] else 'off'}")
    with st.expander('Preview uploaded data'):
        evidence_table(raw.head(20), width='stretch')
    st.caption('Start accepts the validated data and displayed plan, then fits the candidates. You will review the candidate model and final results before export.')
    if st.button('Upload and start', type='primary', disabled=prepared is None, key=key('start')):
        new_id = store.create(content, filename, raw, prepared, config, parent['run_id'] if parent else None)
        # Set a recovery destination before approvals: failure leaves a saved,
        # reviewable revision rather than silently creating another on retry.
        st.query_params['run'] = new_id
        st.session_state.creating = False
        st.session_state.pop('edit_parent', None)
        start_screening(store, new_id)
        st.rerun()
