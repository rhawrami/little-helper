"""Verified wheels, offline images and untimed correctness checks for the JSON pilot.

Reuses the dataframe campaign's wheel verification, dedicated rootless Podman
store and container isolation. Nothing here times a workload; see
serialization_campaign for that.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from packaging.version import Version

from .. import paths
from .df_artifacts import acquire, artifact_index, sha256
from .df_backend import (DEFAULT_BASE, DEFAULT_ROOT as DATAFRAME_ROOT, PIDS, assert_rootless,
                         inspect_image, isolated_podman_env, launch, now, podman, read, safe_id,
                         verify_context, write)
from .serialization_cases import FILES, PROJECTS, write_fixture

HERE = Path(__file__).parent
CONFIG = paths.REPO / "config" / "benchmarks"
PROTOCOL = CONFIG / "serialization-pilot" / "protocol.json"
LOCK = CONFIG / "serialization-pilot" / "wheel-lock.json"
PREFERRED = CONFIG / "expansion-monthly-2026-12-21" / "preferred-wheels.json"
ROOT = paths.data_dir() / "benchmark-local" / "serialization-v1"
PYTHON = "3.11.16"
CONTROL = "stdlib-json"
MODULES = ("df_metrics.py", "serialization_cases.py", "serialization_validate.py", "serialization_worker.py")
JOBS = 6  # untimed work only; a timing campaign must run one worker at a time


def build_lock(preferred_path):
    """One environment per selected release, plus a standard-library control."""
    environments = []
    for row in read(preferred_path):
        if row["package"] not in PROJECTS or row["python"] != PYTHON:
            continue
        environments.append({"id": f"{row['package']}-{row['version']}", "package": row["package"],
                             "version": row["version"], "pilot": True, "bridge": False,
                             "pins": {row["package"]: row["version"]},
                             "cutoffs": row["cutoffs"], "artifacts": [row["preferred_artifact"]]})
    environments.sort(key=lambda e: (PROJECTS.index(e["package"]), Version(e["version"])))
    if len({e["id"] for e in environments}) != len(environments):
        raise ValueError("a release maps to more than one wheel")
    environments.append({"id": f"{CONTROL}-{PYTHON}", "package": CONTROL, "version": PYTHON,
                         "pilot": True, "bridge": False, "pins": {}, "cutoffs": [], "artifacts": []})
    return {"schema_version": 1, "kind": "serialization_wheel_lock", "python": PYTHON,
            "platform": "Linux glibc x86-64", "preferred_wheels_sha256": sha256(preferred_path),
            "environments": environments}


def endpoints(environments):
    """Oldest and newest selected release of each library, and the control."""
    chosen = []
    for project in (*PROJECTS, CONTROL):
        group = [e["id"] for e in environments if e["package"] == project]
        chosen += [group[0], group[-1]]
    return set(chosen)


def stage(lock_path, protocol_path, base_path, root, output):
    lock, base, root, output = read(lock_path), read(base_path), Path(root), Path(output)
    report = read(root / "verified-wheels.json")
    if report["lock_sha256"] != sha256(lock_path):
        raise ValueError("verified wheels belong to another lock")
    if base["python_version"] != lock["python"]:
        raise ValueError("base image Python differs from lock")
    index = artifact_index(lock["environments"])
    package = output / "app" / "little_helper" / "performance"
    package.mkdir(parents=True)
    for sub in ("wheels", "requirements"):
        (output / sub).mkdir()
    for filename, artifact in index.items():
        source = root / "wheels" / filename
        if sha256(source) != artifact["sha256"]:
            raise ValueError(f"unverified artifact {filename}")
        os.link(source, output / "wheels" / filename)
    for directory in (package.parent, package):
        (directory / "__init__.py").write_text("")
    for module in MODULES:
        shutil.copy2(HERE / module, package / module)
    shutil.copy2(protocol_path, output / "app" / "protocol.json")
    for env in lock["environments"]:
        (output / "requirements" / f"{safe_id(env['id'])}.txt").write_text("".join(
            f"{a['package']}=={a['version']} --hash=sha256:{a['sha256']}\n" for a in env["artifacts"]))
    (output / "Containerfile").write_text(f"""FROM {base['image']} AS build
RUN python -c "import sys; assert '.'.join(map(str, sys.version_info[:3])) == '{lock['python']}'" \\
 && python -m venv /opt/bench-env
COPY wheels /wheels
COPY requirements.txt /tmp/requirements.txt
RUN if [ -s /tmp/requirements.txt ]; then /opt/bench-env/bin/python -m pip install --no-index --no-deps --require-hashes --no-cache-dir --no-compile --find-links=/wheels -r /tmp/requirements.txt; fi \\
 && /opt/bench-env/bin/python -m pip check
FROM {base['image']}
COPY app /app
COPY --from=build /opt/bench-env /opt/bench-env
ENV PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 LANG=C.UTF-8 LC_ALL=C.UTF-8 TZ=UTC HOME=/scratch TMPDIR=/scratch
WORKDIR /app
ENTRYPOINT ["/opt/bench-env/bin/python", "-B", "-m", "little_helper.performance.serialization_worker"]
""")
    files = {p.relative_to(output).as_posix(): sha256(p) for p in sorted(output.rglob("*")) if p.is_file()}
    write(output / "context.json", {"schema_version": 1, "created_utc": now(), "base_image": base["image"],
                                    "lock_sha256": sha256(lock_path), "protocol_sha256": sha256(protocol_path),
                                    "environments": lock["environments"], "files": files})


def build(context, output, only=None):
    """Build missing images offline from a verified context; existing matches are reused."""
    context = Path(context).resolve()
    manifest = verify_context(context)
    digest = sha256(context / "context.json")
    env = isolated_podman_env(DATAFRAME_ROOT / "image-context")
    assert_rootless(env)
    inspect_image(manifest["base_image"], env)  # must already be present: never pulled here
    chosen = [e for e in manifest["environments"] if only is None or e["id"] in only]

    def one(e):
        tag = f"localhost/lh-json-{e['id']}:{digest[:12]}"
        try:
            info = inspect_image(tag, env)
        except subprocess.CalledProcessError:
            print(f"build {e['id']}", flush=True)
            with tempfile.TemporaryDirectory(dir=context.parent, prefix=".json-build-") as tmp:
                mini = Path(tmp)
                shutil.copytree(context / "app", mini / "app")
                (mini / "wheels").mkdir()
                for a in e["artifacts"]:
                    os.link(context / "wheels" / a["filename"], mini / "wheels" / a["filename"])
                shutil.copy2(context / "Containerfile", mini)
                shutil.copy2(context / "requirements" / f"{e['id']}.txt", mini / "requirements.txt")
                podman("build", "--quiet", "--platform=linux/amd64", "--network=none", "--http-proxy=false",
                       "--pull=never", "--label", f"lh.context_sha256={digest}", "--label",
                       f"lh.environment={e['id']}", "--tag", tag, str(mini), env=env, stdout=subprocess.DEVNULL)
            info = inspect_image(tag, env)
        labels = info.get("Labels") or info["Config"]["Labels"]
        if labels.get("lh.context_sha256") != digest or labels.get("lh.environment") != e["id"]:
            raise ValueError(f"image provenance mismatch: {tag}")
        if not re.fullmatch(r"[a-f0-9]{64}", info["Id"].removeprefix("sha256:")):
            raise ValueError("unexpected image ID")
        return e["id"], {"image_id": info["Id"], "package": e["package"], "version": e["version"]}

    with ThreadPoolExecutor(JOBS) as pool:
        images = dict(pool.map(one, chosen))
    os.sync()  # new image layers otherwise stall the containers started next
    write(output, {"schema_version": 1, "context_sha256": digest, "built_utc": now(), "images": images})


def verify_fixture(path, protocol, scale):
    path = Path(path)
    manifest = read(path / "manifest.json")
    if set(manifest["files"]) != set(FILES):
        raise ValueError("incomplete fixture manifest")
    if manifest["seed"] != protocol["fixture_seed"] or manifest["scale"] != protocol["scales"][scale]:
        raise ValueError(f"fixture does not match the protocol's {scale} scale")
    for entry in manifest["files"].values():
        if sha256(path / entry["file"]) != entry["sha256"]:
            raise ValueError(f"fixture changed: {entry['file']}")
    return sha256(path / "manifest.json")


def request_for(protocol, image, cpu, fixture_sha, mode, **extra):
    limits = protocol["execution"]
    return {"mode": mode, "project": image["package"], "version": image["version"], "threads": 1, "cpus": [cpu],
            "cpu_binding": "process-affinity", "memory_cap_bytes": limits["memory_cap_bytes"],
            "swap_cap_bytes": limits["swap_cap_bytes"], "pids_limit": PIDS,
            "fixture_manifest_sha256": fixture_sha, **extra}


def launch_recorded(*args):
    """Launch one worker; a container that cannot be cleaned up is a recorded failure, not a crash."""
    try:
        return launch(*args)
    except (RuntimeError, subprocess.TimeoutExpired) as exc:
        return {"status": "infrastructure_failure", "error": f"{type(exc).__name__}: {exc}"}


def verify_images(context, images_path):
    """Images, staged context and the code and protocol in this checkout must all agree."""
    context = Path(context)
    manifest, images = verify_context(context), read(images_path)
    if images["context_sha256"] != sha256(context / "context.json"):
        raise ValueError("images do not match staged context")
    if manifest["protocol_sha256"] != sha256(PROTOCOL) or manifest["lock_sha256"] != sha256(LOCK):
        raise ValueError("protocol or wheel lock changed since the images were staged")
    for module in MODULES:
        if manifest["files"][f"app/little_helper/performance/{module}"] != sha256(HERE / module):
            raise ValueError(f"{module} changed since the images were staged")
    return manifest, images


def check(context, images_path, fixture, scale, output, timeout=600):
    """Run every image's contract checks in isolation; the report keeps failures."""
    output, protocol = Path(output), read(PROTOCOL)
    manifest, images = verify_images(context, images_path)
    fixture_sha = verify_fixture(fixture, protocol, scale)
    cases = [c["id"] for c in protocol["cases"]]
    env = isolated_podman_env(DATAFRAME_ROOT / "image-context")
    assert_rootless(env)
    output.mkdir(parents=True)
    cpus = sorted(os.sched_getaffinity(0))

    def one(item):
        number, (eid, image) = item
        request = request_for(protocol, image, cpus[number % len(cpus)], fixture_sha, "validate")
        data = launch_recorded(image["image_id"], fixture, output / eid, request, timeout, env)
        ok = (data.get("status") == "contract_checks_only_not_timing_authorization"
              and [c["id"] for c in data["cases"]] == cases
              and all(c["status"] == "valid" for c in data["cases"])
              and data["fixture_manifest_sha256"] == fixture_sha
              and data["protocol_sha256"] == manifest["protocol_sha256"])
        bad = [f"{c['id']}: {c['error']}" for c in data.get("cases", []) if c["status"] != "valid"]
        print(f"{eid}: {'valid' if ok else 'FAILED'}",
              *(bad or ([] if ok else [data.get("error"), data.get("stderr_tail")])), sep="\n    " if not ok else " ", flush=True)
        return eid, {"valid": ok, "image_id": image["image_id"], **data}

    with ThreadPoolExecutor(JOBS) as pool:
        results = dict(pool.map(one, enumerate(images["images"].items())))
    valid = all(r["valid"] for r in results.values())
    write(output / "validation.json", {"schema_version": 1, "mode": "validate", "status": "valid" if valid else "failed",
                                       "context_sha256": images["context_sha256"], "images_sha256": sha256(images_path),
                                       "fixture_manifest_sha256": fixture_sha, "scale": scale, "cases": cases, "environments": results,
                                       "completed_utc": now()})
    return valid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("lock", help="write the wheel lock from the monthly panel")
    commands.add_parser("acquire", help="download and verify the locked wheels from PyPI")
    p = commands.add_parser("stage")
    p.add_argument("context")
    p = commands.add_parser("build")
    p.add_argument("context"); p.add_argument("images"); p.add_argument("--endpoints", action="store_true")
    p = commands.add_parser("fixture")
    p.add_argument("scale")
    p = commands.add_parser("check", help="untimed correctness checks")
    p.add_argument("context"); p.add_argument("images"); p.add_argument("scale"); p.add_argument("output")
    args = parser.parse_args()
    root = args.root
    if args.command == "lock":
        write(LOCK, build_lock(PREFERRED))
    elif args.command == "acquire":
        acquire(LOCK, root)
    elif args.command == "stage":
        stage(LOCK, PROTOCOL, DEFAULT_BASE, root, root / args.context)
    elif args.command == "build":
        only = endpoints(read(LOCK)["environments"]) if args.endpoints else None
        build(root / args.context, root / args.images, only)
    elif args.command == "fixture":
        protocol = read(PROTOCOL)
        write_fixture(root / f"fixture-{args.scale}", protocol["scales"][args.scale], protocol["fixture_seed"])
    elif not check(root / args.context, root / args.images, root / f"fixture-{args.scale}", args.scale, root / args.output):
        raise SystemExit("some environments failed; see validation.json")


if __name__ == "__main__":
    main()
