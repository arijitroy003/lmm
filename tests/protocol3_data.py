import numpy as np
import polars as pl
from pipeline.preprocessing import prepare


def dataset(family='Gaussian_LMM', groups=2, seed=240):
    rng=np.random.default_rng(seed); rows=[]
    for animal in range(30):
        a=rng.normal(0,.5)
        for section in range(3):
            s=rng.normal(0,.35)
            for condition in range(groups):
                for fov in range(4):
                    eta=1.5+a+s+.3*condition
                    mu=np.exp(eta)
                    if family=='Gaussian_LMM': y=20+4*a+4*s+2*condition+rng.normal(0,1.2)
                    elif family=='Gamma_GLMM': y=rng.gamma(6,mu/6)
                    elif family=='Poisson_GLMM': y=rng.poisson(mu)
                    elif family=='NegBinomial_GLMM': y=rng.negative_binomial(4,4/(4+mu))
                    else:
                        prob=1/(1+np.exp(-(eta-2)))
                        y=rng.beta(prob*20,(1-prob)*20)
                        if family=='OrderedBeta_GLMM': y=0 if y<.3 else 1 if y>.75 else y
                    trials=int(rng.integers(25,100))
                    successes=int(rng.binomial(trials,y)) if family=='BetaBinomial_GLMM' else 0
                    rows.append((str(animal),f'C{condition+1}',float(y),str(section),f'{condition}-{fov}',successes,trials))
    return pl.DataFrame(rows,schema=['mouse','tx','intensity','section','fov','successes','trials'],orient='row')


def prepared(family='Gaussian_LMM',groups=2):
    raw=dataset(family,groups)
    options=dict(section='section',fov='fov',scale='proportion' if 'Beta' in family else 'unbounded')
    if family=='BetaBinomial_GLMM': options.update(successes='successes',trials='trials')
    kind='discrete' if family in {'Poisson_GLMM','NegBinomial_GLMM'} else 'continuous'
    return prepare(raw,'mouse','tx','intensity',kind,**options)
