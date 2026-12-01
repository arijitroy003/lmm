"""Deploy a tested main revision to staging; never touch the production service."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from urllib.request import Request, urlopen

PROJECT = "lmm-stage"
SERVICE = "lmm_pipeline_stage"
TARGET = "http://127.0.0.1:8502"
ACTIVE = "'screening_queued','screening_running','refit_queued','refit_running','final_queued','final_running'"
# Execute inside the existing image: use its DuckDB version, not a host installation.
ACTIVITY = r'''
import contextlib, fcntl, json, os
from pathlib import Path
import duckdb
busy = []
for path in Path('/data').rglob('data.duckdb'):
    with contextlib.ExitStack() as stack:
        if not os.environ.get('STAGING_OFFLINE'):
            lock = stack.enter_context((path.parent / '.database.lock').open('a+'))
            fcntl.flock(lock, fcntl.LOCK_EX)
        con = duckdb.connect(str(path), read_only=True)
        try:
            tables = {r[0] for r in con.execute('SHOW TABLES').fetchall()}
            count = 0
            if 'workflow_runs' in tables:
                count += con.execute("SELECT count(*) FROM workflow_runs WHERE status IN (__ACTIVE__)").fetchone()[0]
            if 'workflow_figure_attempts' in tables:
                count += con.execute("SELECT count(*) FROM workflow_figure_attempts WHERE status='running'").fetchone()[0]
            if count:
                busy.append({'store': str(path.relative_to('/data')), 'active': count})
        finally:
            con.close()
print(json.dumps(busy))
'''.replace("__ACTIVE__", ACTIVE)


def run(*args, timeout=120):
    result = subprocess.run([str(a) for a in args], capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"{args[0]} failed: {result.stderr[-4000:]}")
    return result.stdout.strip()


def latest_main(repository, token):
    request = Request(f"https://api.github.com/repos/{repository}/git/ref/heads/main",
                      headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
    with urlopen(request, timeout=30) as response:
        return json.load(response)["object"]["sha"]


def extract_source(archive, release):
    # Source is copied into an image owned by root but executed as an unprivileged
    # user. Do not apply the private backup umask to these application files.
    previous = os.umask(0o022)
    try:
        run("tar", "-xf", archive, "-C", release)
    finally:
        os.umask(previous)


def validate_serve(config, dns):
    """Reject public staging or an occupied 8443 route; leave production 443 alone."""
    endpoint = f"{dns}:8443"
    if config.get("AllowFunnel", {}).get(endpoint):
        raise RuntimeError("Port 8443 is public through Funnel; staging requires private Serve.")
    web = config.get("Web", {}).get(endpoint)
    if web and web.get("Handlers") != {"/": {"Proxy": TARGET}}:
        raise RuntimeError("Tailscale port 8443 is already serving another target.")
    tcp = config.get("TCP", {}).get("8443")
    if tcp and not tcp.get("HTTPS"):
        raise RuntimeError("Tailscale port 8443 is occupied by a non-HTTPS service.")


def stage_containers(containers, root, adopt=False):
    found = []
    for container in containers:
        labels = container["Config"].get("Labels") or {}
        owned = labels.get("com.docker.compose.project") == PROJECT and labels.get("com.docker.compose.service") == SERVICE
        published = any(p.get("HostPort") == "8502" for ports in container["NetworkSettings"].get("Ports", {}).values() for p in (ports or []))
        if published and not owned:
            if not adopt or labels.get("com.docker.compose.service") != SERVICE:
                raise RuntimeError("Port 8502 belongs to an unmanaged container; migrate its store before deploying.")
            mounts = {m["Destination"]: Path(m["Source"]).resolve() for m in container["Mounts"]}
            working = Path(labels.get("com.docker.compose.project.working_dir", "/")).resolve()
            if mounts.get("/data") != working / "data_store_stage" or mounts.get("/app/logs") != working / "logs_stage":
                raise RuntimeError("Legacy staging must use its own data_store_stage/logs_stage directories.")
            if any(m.get("Source") == str(mounts["/data"]) for other in containers if other["Id"] != container["Id"] for m in other["Mounts"]):
                raise RuntimeError("Legacy staging shares its data mount with another container; refusing adoption.")
            found.append(dict(container, legacy_root=str(working)))
        if owned:
            mounts = {m["Destination"]: Path(m["Source"]).resolve() for m in container["Mounts"]}
            if mounts.get("/data") != (root / "data_store_stage").resolve():
                raise RuntimeError("Existing staging container uses a different store; refusing to replace it.")
            found.append(container)
    if len(found) > 1:
        raise RuntimeError("Multiple staging containers found; inspect the host before deploying.")
    return found[0] if found else None


def import_legacy(source, root):
    """Copy stopped staging state; never move/delete the original workspace."""
    if source.resolve() == root.resolve():
        return  # Already in the managed location: use the same store and back it up.
    names = [name for name in ("data_store_stage", "logs_stage", ".env") if (source / name).exists()]
    for name in names:
        destination = root / name
        if destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
            raise RuntimeError("Managed staging destination is not empty; refusing to overwrite it.")
    temporary = Path(tempfile.mkdtemp(prefix="staging-import-", dir=root))
    for name in names:
        if (source / name).is_dir():
            shutil.copytree(source / name, temporary / name, symlinks=True)
        else:
            shutil.copy2(source / name, temporary / name)
    for name in names:
        if (root / name).is_dir():
            (root / name).rmdir()  # Only the empty destination checked above.
        (temporary / name).rename(root / name)
    temporary.rmdir()


def compose(root, release, *args):
    command = ["docker", "compose", "--project-name", PROJECT, "--project-directory", str(root),
               "-f", str(release / "compose.yml"), "-f", str(release / "staging.json"), "--profile", "stage", *args]
    if args[0] == "build":
        subprocess.run(command, check=True, timeout=3600)  # Keep build output visible in Actions.
        return ""
    return run(*command, timeout=3600)


def health(url):
    for _ in range(24):
        try:
            with urlopen(url + "/_stcore/health", timeout=5) as response:
                if response.status == 200 and response.read().strip() == b"ok":
                    return
        except OSError:
            pass
        time.sleep(5)
    raise RuntimeError(f"Health check failed: {url}")


def capture_container_logs(root, release, backup):
    try:
        container = compose(root, release, "ps", "-aq", SERVICE)
        if container:
            diagnostics = subprocess.run(["docker", "logs", "--tail", "100", container], capture_output=True, text=True, timeout=30)
            (backup / "container.log").write_text(diagnostics.stdout + diagnostics.stderr)
            print(diagnostics.stderr[-4000:], flush=True)
    except Exception as diagnostic_error:
        print(f"Could not capture container diagnostics: {diagnostic_error}", flush=True)


def deploy(revision):
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("A full commit SHA is required.")
    repository = os.environ["GITHUB_REPOSITORY"]
    token = os.environ["GH_TOKEN"]
    if latest_main(repository, token) != revision:
        print("Skipping superseded main revision.", flush=True)
        return
    if run("git", "rev-parse", "HEAD") != revision:
        raise RuntimeError("Checkout does not match the tested revision.")
    os.umask(0o077)
    root = Path.home() / "deployments" / "lmm-stage"
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".deploy.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        deploy_locked(root, revision, repository, token)


def deploy_locked(root, revision, repository, token):
    ts = shutil.which("tailscale")
    if not ts:
        app_cli = Path("/Applications/Tailscale.app/Contents/MacOS/Tailscale")
        ts = str(app_cli) if app_cli.exists() else None
    if not ts:
        raise RuntimeError("Install the Tailscale CLI for the deployment runner user.")
    status = json.loads(run(ts, "status", "--json"))
    if status.get("BackendState") != "Running":
        raise RuntimeError("The deployment host must already be signed in to Tailscale.")
    dns = status["Self"]["DNSName"].rstrip(".")
    validate_serve(json.loads(run(ts, "serve", "status", "--json")) or {}, dns)
    ids = run("docker", "ps", "-aq").split()
    existing = stage_containers(json.loads(run("docker", "inspect", *ids)) if ids else [], root,
                                adopt=os.environ.get("STAGING_ADOPT_EXISTING") == "true")
    legacy = Path(existing["legacy_root"]) if existing and existing.get("legacy_root") else None
    current = root / "current.json"
    previous = json.loads(current.read_text()) if current.exists() else None
    if existing and not previous and not legacy:
        raise RuntimeError("Existing staging has no deployment manifest; migrate it explicitly before automation.")
    if legacy and previous:
        raise RuntimeError("Managed staging already has a manifest; refusing legacy adoption.")
    if legacy:
        print(f"Adopting existing staging from {legacy}; original files/container will be retained.", flush=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    rollback_image = None
    if existing or previous:
        rollback_image = f"lmm-stage:rollback-{timestamp}"
        run("docker", "tag", existing["Image"] if existing else previous["image"], rollback_image)
    release = root / "releases" / revision
    release.mkdir(parents=True, exist_ok=True)
    archive = root / "source.tar"
    run("git", "archive", "--format=tar", "--output", archive, revision)
    extract_source(archive, release)
    archive.unlink()
    image = f"lmm-stage:{revision}"
    override = {"services": {SERVICE: {"build": {"context": str(release)}, "image": image,
                "labels": {"org.opencontainers.image.revision": revision}}}}
    (release / "staging.json").write_text(json.dumps(override))
    print(f"Building staging revision {revision}; production is unchanged.", flush=True)
    compose(root, release, "build", SERVICE)
    run("docker", "run", "--rm", "--network", "none", image, "python", "-c",
        "from pathlib import Path; [(p.open('rb').close()) for p in Path('/app').rglob('*') if p.is_file()]")
    if latest_main(repository, token) != revision:
        print("Skipping cutover: a newer main revision arrived during the build.", flush=True)
        return
    for name in ("data_store_stage", "logs_stage"):
        directory = root / name
        if not directory.exists():
            directory.mkdir()
            # The parent deployment directory is private (0700); allow the image's
            # non-root UID to write bind mounts without changing existing ownership.
            directory.chmod(0o777)
    run("docker", "run", "--rm", "--network", "none", "-v", f"{root / 'data_store_stage'}:/data", image,
        "python", "-c", "from pathlib import Path; p=Path('/data/.deployment-write-check'); p.write_text(''); p.unlink()")
    if existing:
        if existing["State"]["Running"]:
            deadline = time.monotonic() + 1800
            while json.loads(run("docker", "exec", existing["Id"], "python", "-c", ACTIVITY)):
                if time.monotonic() >= deadline:
                    raise RuntimeError("Staging still has active analyses/figures after 30 minutes; deployment deferred.")
                print("Waiting for staging analyses and figures to finish…", flush=True)
                time.sleep(15)
            if latest_main(repository, token) != revision:
                print("Skipping cutover: a newer main revision arrived while draining.", flush=True)
                return
            run("docker", "stop", existing["Id"])
    backup = root / "backups" / timestamp
    backup.mkdir(parents=True)
    imported = False
    try:
        if legacy:
            import_legacy(legacy, root)
            imported = legacy.resolve() != root.resolve()
        # Catch work started between the last poll and stop before replacing the image.
        probe_image = existing["Image"] if existing else image
        data = root / "data_store_stage"
        if data.exists():
            busy = json.loads(run("docker", "run", "--rm", "--network", "none", "-e", "STAGING_OFFLINE=1",
                                  "-v", f"{data}:/data:ro", probe_image, "python", "-c", ACTIVITY))
            if busy:
                raise RuntimeError("Staging work appeared during cutover; leaving the old version in place.")
        with tarfile.open(backup / "state.tar.gz", "w:gz") as tar:
            for name in ("data_store_stage", "logs_stage", ".env", "current.json"):
                if (root / name).exists():
                    tar.add(root / name, arcname=name)
    except Exception:
        if legacy and imported:
            abandoned = backup / "aborted-import"
            abandoned.mkdir()
            for name in ("data_store_stage", "logs_stage", ".env"):
                if (root / name).exists():
                    shutil.move(str(root / name), str(abandoned / name))
        if existing and existing["State"]["Running"]:
            run("docker", "start", existing["Id"])
        raise
    try:
        compose(root, release, "up", "-d", "--no-deps", "--no-build", "--wait", "--wait-timeout", "180", SERVICE)
        health(TARGET)
        run(ts, "serve", "--bg", "--https=8443", TARGET, timeout=60)
        serve = json.loads(run(ts, "serve", "status", "--json"))
        validate_serve(serve, dns)
        if serve.get("Web", {}).get(f"{dns}:8443", {}).get("Handlers", {}).get("/", {}).get("Proxy") != TARGET:
            raise RuntimeError("Private staging Serve route was not installed.")
        url = f"https://{dns}:8443"
        health(url)
        container = compose(root, release, "ps", "-q", SERVICE)
        if run("docker", "inspect", "--format", '{{index .Config.Labels "org.opencontainers.image.revision"}}', container) != revision:
            raise RuntimeError("Served container revision does not match the tested commit.")
    except Exception:
        # Preserve failed state before restoring the consistent pre-cutover snapshot.
        capture_container_logs(root, release, backup)
        compose(root, release, "stop", SERVICE)
        failed = backup / "failed-state"
        failed.mkdir()
        for name in ("data_store_stage", "logs_stage", ".env", "current.json"):
            if (root / name).exists():
                shutil.move(str(root / name), str(failed / name))
        run("tar", "-xzpf", backup / "state.tar.gz", "-C", root)
        if previous:
            old_release = Path(previous["release"])
            old_override = json.loads((old_release / "staging.json").read_text())
            old_override["services"][SERVICE]["image"] = rollback_image
            (old_release / "staging.json").write_text(json.dumps(old_override))
            compose(root, old_release, "up", "-d", "--no-deps", "--no-build", "--wait", "--wait-timeout", "180", SERVICE)
            health(TARGET)
        else:
            compose(root, release, "rm", "-f", SERVICE)
            if legacy:
                # Leave imported snapshots as evidence, but allow a clean retry from
                # the original store after the old container is restored.
                if legacy.resolve() != root.resolve():
                    restored_import = backup / "restored-import"
                    restored_import.mkdir()
                    for name in ("data_store_stage", "logs_stage", ".env"):
                        if (root / name).exists():
                            shutil.move(str(root / name), str(restored_import / name))
                run("docker", "start", existing["Id"])
                health(TARGET)
        raise
    manifest = {"revision": revision, "release": str(release), "image": image, "url": url, "backup": str(backup),
                "legacy_source": str(legacy) if legacy else None}
    temp = root / "current.json.tmp"
    temp.write_text(json.dumps(manifest, indent=2))
    temp.replace(current)
    print(f"Staging deployed and healthy: {url} ({revision})", flush=True)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
            summary.write(f"### Staging deployed\n\n- Revision: `{revision}`\n- Private URL: {url}\n- Source, data backup and rollback image retained on the host.\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision")
    deploy(parser.parse_args().revision)
