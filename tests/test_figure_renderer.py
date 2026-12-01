"""The CSV boundary must preserve categorical labels exactly in all plot layers."""
import json
import shutil
import subprocess
from pathlib import Path

import polars as pl
import pytest

from pipeline.figures import build_spec


@pytest.mark.integration
@pytest.mark.skipif(shutil.which('Rscript') is None, reason='R unavailable')
@pytest.mark.parametrize('levels', [
    ['0', '1'],
    ['01', '1'],
    ['FALSE', 'TRUE'],
    ['NA', 'NULL'],
    ['C1', 'C2'],
    ['0', '1', '01', 'NA'],
])
def test_renderer_preserves_condition_labels(tmp_path, levels):
    frame = pl.DataFrame([
        {'Animal': animal, 'Condition': level, 'Response': float(10 + group + observation)}
        for group, level in enumerate(levels)
        for animal in ['001', '002']
        for observation in range(4)
    ])
    result = dict(condition_levels=levels, primary_test={'p_value': .0068},
        emmeans=[dict(Condition=level, estimate=11.5 + group, SE=.25)
                 for group, level in enumerate(levels)],
        pairwise=[dict(group1=a, group2=b, adjustment='tukey', **{'p.value': .5})
                  for i, a in enumerate(levels) for b in levels[i + 1:]])
    # Reordering must preserve label-to-colour and layer-to-group associations.
    spec = build_spec(frame, result, {'order': list(reversed(levels))})
    (tmp_path / 'spec.json').write_text(json.dumps(spec))
    frame.write_csv(tmp_path / 'observations.csv')
    run = subprocess.run(['Rscript', 'tests/test_figure_renderer.R', str(tmp_path)],
                         capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stdout + run.stderr
    assert (tmp_path / 'figure.png').read_bytes().startswith(b'\x89PNG')
    assert (tmp_path / 'figure.pdf').read_bytes().startswith(b'%PDF')
