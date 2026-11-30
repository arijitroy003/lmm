import json
import hashlib
import os
import selectors
import signal
import time
from functools import lru_cache
from importlib.metadata import version
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def run_models(prepared, *, simulations=500, seed=42, additive=False, timeout=600, selected_family=None, bootstrap=False, bootstrap_replicates=500, bootstrap_timeout=7200, response_units=""):
    if not 250 <= simulations <= 10000:
        raise ValueError("Use between 250 and 10000 DHARMa simulations.")
    if not 0 <= seed <= 2147483647:
        raise ValueError("Seed must be a nonnegative 32-bit integer.")
    if not 500 <= bootstrap_replicates <= 10000 or not 10 <= bootstrap_timeout <= 86400:
        raise ValueError("Invalid bootstrap replicate count or timeout.")
    rscript = shutil.which("Rscript")
    if not rscript:
        raise RuntimeError("Rscript is unavailable. Start the Docker environment or install R and run Rscript r/install.R.")
    with tempfile.TemporaryDirectory(prefix="lmm-") as tmp:
        folder = Path(tmp)
        prepared.frame.write_csv(folder / "input.csv")
        config = {"outcome_type": prepared.profile["outcome_type"], "simulations": simulations,
                  "seed": seed, "additive": additive, "profile": prepared.profile, "scale": prepared.profile.get("scale", "unbounded"),
                  "attempt_id": "cli", "response_units": response_units, "bootstrap": bootstrap, "bootstrap_replicates": bootstrap_replicates}
        if selected_family is not None:
            config["selected_family"] = selected_family
        (folder / "config.json").write_text(json.dumps(config))
        try:
            process = subprocess.run([rscript, str(ROOT / "r/analysis.R"), str(folder / "input.csv"),
                                      str(folder / "config.json"), str(folder / "result.json")],
                                     capture_output=True, text=True, timeout=bootstrap_timeout if bootstrap else timeout, check=False)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"R analysis exceeded the {timeout}-second time limit.") from exc
        if process.returncode != 0 or not (folder / "result.json").exists():
            raise RuntimeError(f"R analysis failed:\n{process.stderr[-12000:]}\n{process.stdout[-2000:]}")
        result = json.loads((folder / "result.json").read_text())
        result["engine_log"] = process.stderr[-12000:]
        result.setdefault("provenance", {}).update(
            engine_sha256=hashlib.sha256((ROOT / "r/analysis.R").read_bytes()).hexdigest(),
            protocol_sha256=hashlib.sha256((ROOT / "r/protocol.R").read_bytes()).hexdigest(),
            python_packages={name: version(name) for name in ("polars", "duckdb", "pyarrow", "fastexcel")},
        )
        return result

# Staged execution used by the guided workflow. The legacy one-shot CLI remains
# available for scripted analyses and does not produce an approved export.


class AnalysisCancelled(RuntimeError):
    pass


@lru_cache(maxsize=1)
def runtime_info():
    executable = shutil.which("Rscript")
    if not executable:
        return {"available": False, "error": "Rscript is unavailable. Use the Docker app."}
    try:
        p = subprocess.run([executable, str(ROOT / "r/check.R")], capture_output=True, text=True, timeout=45)
        if p.returncode:
            return {"available": False, "error": p.stderr[-2000:]}
        return {"available": True, **json.loads(p.stdout)}
    except (subprocess.SubprocessError, ValueError, OSError) as exc:
        return {"available": False, "error": str(exc)}


@lru_cache(maxsize=1)
def engine_identity():
    payload = {"runtime": runtime_info(), "python": {p: version(p) for p in ("polars", "duckdb", "pyarrow", "fastexcel")},
               "sources": {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest()
                           for p in ("r/analysis.R", "r/protocol.R", "r/inference.R", "pipeline/preprocessing.py", "pipeline/engine.py", "pipeline/workflow.py", "pipeline/worker.py")}}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _terminate(process):
    if process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        except ProcessLookupError:
            pass


def execute_process(command, directory, *, on_event, cancelled, timeout, bootstrap_timeout=None):
    """Stream real events; poll cancellation/heartbeat even when R is silent."""
    directory = Path(directory)
    started = time.monotonic()
    bootstrap_started = None
    process = None
    with (directory / "stderr.log").open("w") as err, (directory / "stdout.log").open("w") as out:
        try:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=err,
                                       bufsize=0, start_new_session=True)
            pending = b""
            def consume(line):
                nonlocal bootstrap_started
                line = line.decode("utf-8", errors="replace")
                out.write(line)
                out.flush()
                if line.startswith("LMM_EVENT "):
                    event = json.loads(line[len("LMM_EVENT "):])
                    if event["event"] == "bootstrap_started":
                        bootstrap_started = time.monotonic()
                    on_event(event["event"], str(event.get("detail", "")))
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                while selector.get_map() or process.poll() is None:
                    if cancelled():
                        raise AnalysisCancelled("Cancelled before this stage completed.")
                    limit = bootstrap_timeout if bootstrap_started is not None and bootstrap_timeout else timeout
                    clock_start = bootstrap_started if bootstrap_started is not None and bootstrap_timeout else started
                    if time.monotonic() - clock_start > limit:
                        raise TimeoutError(f"{'Bootstrap incomplete: ' if bootstrap_started else ''}Stage exceeded its {limit}-second timeout.")
                    for key, _ in selector.select(timeout=.25):
                        chunk = os.read(key.fileobj.fileno(), 65536)
                        if not chunk:
                            if pending:
                                consume(pending)
                                pending = b""
                            selector.unregister(key.fileobj)
                            continue
                        pending += chunk
                        while b"\n" in pending:
                            line, pending = pending.split(b"\n", 1)
                            consume(line + b"\n")
                process.wait(timeout=5)
                if cancelled():
                    raise AnalysisCancelled("Cancelled before results were accepted.")
                if process.returncode:
                    raise RuntimeError(f"R exited with code {process.returncode}: {(directory / 'stderr.log').read_text()[-6000:]}")
        finally:
            if process is not None:
                _terminate(process)
                if process.stdout:
                    process.stdout.close()


def run_stage(frame, config, directory, *, on_event, cancelled):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    if not runtime_info()["available"]:
        raise RuntimeError(runtime_info()["error"])
    frame.write_csv(directory / "input.csv")
    (directory / "config.json").write_text(json.dumps(config, indent=2))
    execute_process([shutil.which("Rscript"), str(ROOT / "r/analysis.R"), str(directory / "input.csv"),
                     str(directory / "config.json"), str(directory / "result.json")], directory,
                    on_event=on_event, cancelled=cancelled, timeout=config.get("timeout", 600), bootstrap_timeout=config.get("bootstrap_timeout", 7200) if config.get("bootstrap") else None)
    result = json.loads((directory / "result.json").read_text())
    result.setdefault("provenance", {}).update(revision_hash=config["revision_hash"], engine_hash=engine_identity(),
                                               runtime=runtime_info(), mode=config["mode"])
    (directory / "result.json").write_text(json.dumps(result, indent=2))
    return result
