"""One local background worker; UI reruns never own an R process."""
import fcntl
import threading
import time
import polars as pl
from pipeline.workflow import Workflow
from pipeline import engine


class Worker:
    def __init__(self, directory, execute=None):
        self.store = Workflow(directory)
        self.execute = execute or engine.run_stage
        self.stop_event = threading.Event()
        self.thread = None
        self.lock = None
        self.error = None

    def start(self):
        if self.thread and self.thread.is_alive():
            return self
        self.lock = (self.store.directory / ".worker.lock").open("a")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.lock.close()
            self.lock = None
            self.error = "A worker is already active for this data store."
            return self
        self.store.recover()
        self.thread = threading.Thread(target=self._loop, daemon=True, name="lmm-worker")
        self.thread.start()
        return self

    def _loop(self):
        try:
            while not self.stop_event.is_set():
                try:
                    worked = self.run_once()
                    self.error = None
                except Exception as exc:
                    self.error = str(exc)
                    worked = False
                if not worked:
                    self.stop_event.wait(.75)
        finally:
            if self.lock:
                fcntl.flock(self.lock, fcntl.LOCK_UN)
                self.lock.close()
                self.lock = None

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=8)

    def run_once(self):
        claimed = self.store.claim()
        if not claimed:
            return False
        row, attempt, stage, directory = claimed
        run_id = row["run_id"]
        last_heartbeat = 0
        def cancelled():
            nonlocal last_heartbeat
            if self.stop_event.is_set():
                return True
            now = time.monotonic()
            if now - last_heartbeat >= .5:
                last_heartbeat = now
                return self.store.heartbeat(run_id, attempt)
            return False
        try:
            config = dict(row["config"], mode=stage, revision_hash=row["revision_hash"], attempt_id=attempt)
            config["checkpoint_path"] = str(directory / "checkpoint.rds") if stage == "screen" else self.store.checkpoint(run_id, (row.get("pending_operation") or {}).get("candidate_id") if stage == "refit" else row.get("approved_candidate_id"))
            if stage == "refit":
                config["refit_candidate_id"] = row["pending_operation"]["candidate_id"]
                config["output_checkpoint_path"] = str(directory / "checkpoint.rds")
            if stage == "final":
                config["selected_family"] = row.get("approved_family") or row["screening"]["selected_family"]
                config["selected_candidate_id"] = row.get("approved_candidate_id")
                if row.get("approved_candidate_id"):
                    config["approved_formula"] = next(m["formula"] for m in row["screening"]["models"] if m.get("candidate_id") == row["approved_candidate_id"])
            frame = pl.read_parquet(self.store.directory / "uploads" / row["upload_id"] / "processed.parquet")
            result = self.execute(frame, config, directory,
                                  on_event=lambda e, d: self.store.event(run_id, attempt, e, d),
                                  cancelled=cancelled)
            self.store.finish(run_id, attempt, stage, result, directory)
        except engine.AnalysisCancelled as exc:
            self.store.fail(run_id, attempt, exc, cancelled=True)
        except Exception as exc:
            self.store.fail(run_id, attempt, exc)
        return True
