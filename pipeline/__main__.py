"""Run one analysis with python -m pipeline."""
import argparse
import json
from pathlib import Path
from pipeline.preprocessing import read_dataset, prepare
from pipeline.storage import Store
from pipeline.engine import run_models


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--subject", "--animal", dest="subject", required=True)
    parser.add_argument("--treatment", "--condition", dest="treatment", required=True)
    parser.add_argument("--response")
    parser.add_argument("--section", required=True)
    parser.add_argument("--fov", required=True)
    parser.add_argument("--scale", choices=["unbounded", "percent", "proportion"], default="unbounded")
    parser.add_argument("--condition-labels", type=json.loads, help='JSON map from source condition values to displayed labels')
    parser.add_argument("--condition-order", nargs='+', help='Displayed condition labels in analysis order')
    parser.add_argument("--response-units", default='')
    parser.add_argument("--successes")
    parser.add_argument("--trials")
    parser.add_argument("--bootstrap", action="store_true")
    parser.add_argument("--bootstrap-replicates", type=int, choices=range(500, 10001), default=500, metavar="500..10000")
    parser.add_argument("--bootstrap-timeout", type=int, default=7200)
    parser.add_argument("--outcome", choices=["auto", "continuous", "discrete"], default="auto")
    parser.add_argument("--missing", choices=["error", "drop"], default="error")
    parser.add_argument("--simulations", type=int, default=500)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--additive", action="store_true")
    parser.add_argument("--model-family", choices=["Gaussian_LMM", "Gamma_GLMM", "Poisson_GLMM", "NegBinomial_GLMM", "Beta_GLMM", "OrderedBeta_GLMM", "BetaBinomial_GLMM"],
                        help="Explicit eligible model choice; otherwise use the diagnostic-based recommendation.")
    parser.add_argument("--store", default="data_store")
    parser.add_argument("--output", type=Path, default=Path("analysis.json"))
    args = parser.parse_args()
    store = Store(args.store)
    job = None
    try:
        content = args.input.read_bytes()
        raw = read_dataset(content, args.input.name)
        prepared = prepare(raw, args.subject, args.treatment, args.response, args.outcome, args.missing, section=args.section, fov=args.fov, scale=args.scale, successes=args.successes, trials=args.trials, condition_labels=args.condition_labels, condition_order=args.condition_order)
        config = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
        config.update(profile=prepared.profile, warnings=prepared.warnings)
        uid = store.save_upload(content, args.input.name, raw, prepared, config)
        job = store.start_job(uid)
        result = run_models(prepared, simulations=args.simulations, seed=args.seed, additive=args.additive,
                            selected_family=args.model_family, bootstrap=args.bootstrap, bootstrap_replicates=args.bootstrap_replicates, bootstrap_timeout=args.bootstrap_timeout, response_units=args.response_units)
        store.save_result(uid, job, result)
    except Exception as exc:
        if job:
            store.fail_job(job, exc)
        parser.exit(1, f"Analysis failed: {exc}\n")
    args.output.write_text(json.dumps(result, indent=2))
    print(f"Saved {args.output} (job {job}, status {result['status']})")
    if result["status"] != "completed":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
