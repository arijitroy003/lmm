# 🧬 LMM/GLMM Data Analysis Pipeline

Automated end-to-end data pipeline for analyzing experimental datasets using Linear Mixed Models (LMM) and Generalized Linear Mixed Models (GLMM).

## Architecture

| Layer | Technology | Purpose |
|-------|-----------|---------|
| **Web UI** | Streamlit | Data upload, variable mapping, results display |
| **Preprocessing** | Polars | Multi-threaded data wrangling & profiling |
| **Storage** | DuckDB | Embedded analytical database with Arrow integration |
| **Statistics** | R (lme4, glmmTMB, DHARMa, emmeans) | Model fitting, diagnostics & inference |
| **Deployment** | Docker Compose | One-command containerized execution |

## Quick Start

### Docker (Recommended)

```bash
make run
# Open http://localhost:8501
```

### Local Development

```bash
# Install dependencies
make install-python-deps
make install-r-packages

# Run the app
make dev
```

## Statistical Workflow

### Branch A: Continuous Outcomes
1. Fit Gaussian LMM (ML) & Gamma GLMM (ML)
2. Compare AIC → select best model
3. Run DHARMa quantile residual diagnostics
4. Refit Gaussian with REML (if selected)
5. Type III ANOVA with sum-to-zero contrasts
6. EMMs with scale-aware back-transformation

### Branch B: Discrete Outcomes
1. Fit Poisson GLMM
2. DHARMa dispersion test
3. If overdispersed → fit Negative Binomial GLMM (nbinom2)
4. AIC model selection
5. Type III ANOVA & EMMs

## Key Statistical Safeguards

- **REML = FALSE** during AIC model comparison (ML-aligned)
- **contr.sum** globally set for Type III ANOVA compatibility
- **DHARMa** quantile residuals for model diagnostics
- **emmeans** with `type = "response"` for GLMM back-transformation
- **regrid()** for additive pairwise differences on response scale

## Project Structure

```
lmm/
├── app.py                  # Streamlit web application
├── pipeline/
│   ├── __init__.py
│   └── preprocessing.py    # Polars preprocessing pipeline
├── db/
│   ├── __init__.py
│   ├── schema.sql          # DuckDB table definitions
│   └── database.py         # Database manager
├── r_engine/
│   ├── __init__.py
│   ├── analysis.R          # R statistical engine
│   └── executor.py         # Python-R subprocess bridge
├── data_store/             # DuckDB database files
├── logs/                   # Application logs
├── Dockerfile
├── docker-compose.yml
├── Makefile
├── requirements.txt
└── README.md
```

## Requirements

- Python 3.11+
- R 4.3+ with packages: lme4, lmerTest, glmmTMB, DHARMa, car, emmeans, performance
- Docker & Docker Compose (for containerized deployment)
