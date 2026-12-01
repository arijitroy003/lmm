"""Deployment safety checks use synthetic host state; no Docker or user data required."""
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import tarfile

import duckdb
import pytest

spec = importlib.util.spec_from_file_location("deploy_staging", Path(__file__).parents[1] / "scripts/deploy_staging.py")
deploy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deploy)


def test_source_extraction_is_readable_by_container_user_and_restores_private_umask(tmp_path):
    archive = tmp_path / "source.tar"
    with tarfile.open(archive, "w") as tar:
        for name, mode in (("app.py", 0o664), ("runner.sh", 0o775)):
            entry = tarfile.TarInfo(name)
            entry.mode, entry.size = mode, 1
            tar.addfile(entry, io.BytesIO(b"x"))
    release = tmp_path / "release"
    release.mkdir()
    old_mask = os.umask(0o077)
    try:
        deploy.extract_source(archive, release)
        assert stat.S_IMODE((release / "app.py").stat().st_mode) == 0o644
        assert stat.S_IMODE((release / "runner.sh").stat().st_mode) == 0o755
        assert os.umask(0o077) == 0o077
    finally:
        os.umask(old_mask)


def container(root, *, project=deploy.PROJECT):
    return {"Id": "old-container", "Image": "sha256:old-image", "State": {"Running": True},
            "Config": {"Labels": {"com.docker.compose.project": project,
                                  "com.docker.compose.service": deploy.SERVICE}},
            "NetworkSettings": {"Ports": {"8501/tcp": [{"HostPort": "8502"}]}},
            "Mounts": [{"Destination": "/data", "Source": str(root / "data_store_stage")}]}


def test_serve_preserves_production_and_rejects_public_or_occupied_staging():
    config = {"AllowFunnel": {"host.ts.net:443": True},
              "Web": {"host.ts.net:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8501"}}}}}
    before = json.dumps(config)
    deploy.validate_serve(config, "host.ts.net")
    assert json.dumps(config) == before
    config["AllowFunnel"]["host.ts.net:8443"] = True
    with pytest.raises(RuntimeError, match="public"):
        deploy.validate_serve(config, "host.ts.net")
    config["AllowFunnel"].pop("host.ts.net:8443")
    config["Web"]["host.ts.net:8443"] = {"Handlers": {"/": {"Proxy": "http://127.0.0.1:9999"}}}
    with pytest.raises(RuntimeError, match="another target"):
        deploy.validate_serve(config, "host.ts.net")


def test_foreign_stage_container_and_store_are_never_adopted(tmp_path):
    with pytest.raises(RuntimeError, match="unmanaged"):
        deploy.stage_containers([container(tmp_path, project="manual-stage")], tmp_path)
    c = container(tmp_path)
    c["Mounts"][0]["Source"] = str(tmp_path / "production")
    with pytest.raises(RuntimeError, match="different store"):
        deploy.stage_containers([c], tmp_path)


def test_legacy_adoption_is_explicit_and_copies_without_altering_original(tmp_path):
    source = tmp_path / "legacy"
    root = tmp_path / "managed"
    (source / "data_store_stage").mkdir(parents=True)
    (source / "logs_stage").mkdir()
    (source / "data_store_stage" / "saved-run").write_text("preserved")
    root.mkdir()
    c = container(source, project="old-compose")
    c["Config"]["Labels"]["com.docker.compose.project.working_dir"] = str(source)
    c["Mounts"].append({"Destination": "/app/logs", "Source": str(source / "logs_stage")})
    with pytest.raises(RuntimeError, match="unmanaged"):
        deploy.stage_containers([c], root)
    adopted = deploy.stage_containers([c], root, adopt=True)
    assert adopted["legacy_root"] == str(source)
    deploy.import_legacy(source, root)
    assert (root / "data_store_stage" / "saved-run").read_text() == "preserved"
    assert (source / "data_store_stage" / "saved-run").read_text() == "preserved"
    deploy.import_legacy(source, source)
    assert (source / "data_store_stage" / "saved-run").read_text() == "preserved"
    with pytest.raises(RuntimeError, match="not empty"):
        deploy.import_legacy(source, root)
    shared = dict(c, Id="production-container")
    with pytest.raises(RuntimeError, match="shares its data"):
        deploy.stage_containers([c, shared], root, adopt=True)


def test_superseded_commit_skips_without_touching_host(monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "test-token")
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setattr(deploy, "latest_main", lambda *_: "b" * 40)
    monkeypatch.setattr(deploy, "run", lambda *_: pytest.fail("Stale revision touched host"))
    deploy.deploy("a" * 40)


def test_activity_query_covers_shared_and_user_stores(tmp_path, capsys):
    for relative, status in (("data.duckdb", "approved"), ("users/researcher/data.duckdb", "final_running")):
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        with duckdb.connect(str(path)) as con:
            con.execute("CREATE TABLE workflow_runs(status VARCHAR)")
            con.execute("INSERT INTO workflow_runs VALUES (?)", [status])
            con.execute("CREATE TABLE workflow_figure_attempts(status VARCHAR)")
            if status == "final_running":
                con.execute("INSERT INTO workflow_figure_attempts VALUES ('running')")
    code = deploy.ACTIVITY.replace("Path('/data')", f"Path({str(tmp_path)!r})").replace(
        "relative_to('/data')", f"relative_to({str(tmp_path)!r})")
    exec(code, {})
    assert json.loads(capsys.readouterr().out) == [{"store": "users/researcher/data.duckdb", "active": 2}]


@pytest.mark.parametrize("failure", [False, True])
def test_staging_cutover_and_rollback_preserve_data(tmp_path, monkeypatch, failure):
    root = tmp_path
    data = root / "data_store_stage"
    data.mkdir()
    (data / "saved-evidence").write_text("original")
    old_release = root / "releases" / "old"
    old_release.mkdir(parents=True)
    (old_release / "staging.json").write_text(json.dumps({"services": {deploy.SERVICE: {"image": "old"}}}))
    previous = {"release": str(old_release), "image": "old", "revision": "old"}
    (root / "current.json").write_text(json.dumps(previous))
    revision = "a" * 40
    calls = []
    polls = iter(['[{"active":1}]', '[]'])
    def fake_run(*args, **kwargs):
        calls.append(tuple(str(a) for a in args))
        if args[:3] == ("tailscale", "status", "--json"):
            return json.dumps({"BackendState": "Running", "Self": {"DNSName": "host.ts.net."}})
        if args[:3] == ("tailscale", "serve", "status"):
            return json.dumps({"Web": {"host.ts.net:8443": {"Handlers": {"/": {"Proxy": deploy.TARGET}}}}})
        if args[:3] == ("docker", "ps", "-aq"):
            return "old-container"
        if args[:2] == ("docker", "inspect"):
            return revision if "--format" in args else json.dumps([container(root)])
        if args[:2] == ("docker", "exec"):
            return next(polls)
        if args[:2] == ("docker", "run"):
            return "[]"
        if args[:2] == ("git", "archive"):
            Path(args[4]).touch()
        if args[:2] == ("tar", "-xzpf"):
            subprocess.run([str(a) for a in args], check=True)
        return ""
    def fake_compose(root, release, *args):
        calls.append(("compose", str(release), *args))
        assert args[-1] == deploy.SERVICE
        if args[0] == "up" and release != old_release:
            (data / "saved-evidence").write_text("updated")
        return "new-container" if args[0] == "ps" else ""
    def fake_health(url):
        if failure and (data / "saved-evidence").read_text() == "updated":
            raise RuntimeError("new image unhealthy")
    monkeypatch.setattr(deploy.shutil, "which", lambda _: "tailscale")
    monkeypatch.setattr(deploy, "run", fake_run)
    monkeypatch.setattr(deploy, "compose", fake_compose)
    monkeypatch.setattr(deploy, "latest_main", lambda *_: revision)
    monkeypatch.setattr(deploy, "health", fake_health)
    monkeypatch.setattr(deploy, "capture_container_logs", lambda *_: None)
    monkeypatch.setattr(deploy.time, "sleep", lambda _: None)
    if failure:
        with pytest.raises(RuntimeError, match="unhealthy"):
            deploy.deploy_locked(root, revision, "owner/repo", "test-token")
        assert (data / "saved-evidence").read_text() == "original"
        assert json.loads((root / "current.json").read_text()) == previous
        assert next(root.glob("backups/*/failed-state/data_store_stage/saved-evidence")).read_text() == "updated"
    else:
        deploy.deploy_locked(root, revision, "owner/repo", "test-token")
        assert json.loads((root / "current.json").read_text())["revision"] == revision
    assert len([c for c in calls if c[:2] == ("docker", "exec")]) == 2
    assert next(root.glob("backups/*/state.tar.gz")).is_file()
    assert not any("lmm_pipeline_app" in c for c in calls)
