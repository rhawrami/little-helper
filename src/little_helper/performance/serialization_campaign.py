"""Schedule, approval gate, timed runs and summary for the JSON benchmark.

Timing needs --execute, the protocol file's current digest, valid correctness
reports for these exact images, and an idle host. `smoke` exercises the same
worker path on the tiny fixture but discards every timing.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import random
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .df_artifacts import sha256
from .df_backend import (DEFAULT_ROOT as DATAFRAME_ROOT, assert_rootless, check_readiness, inspect_image,
                         isolated_podman_env, now, read, system_snapshot, write)
from .df_summary import conditioned_summary
from .serialization_backend import (CONTROL, JOBS, LOCK, PROJECTS, PROTOCOL, ROOT, endpoints, launch_recorded, request_for,
                                    verify_fixture, verify_images)

CONTEXT, IMAGES = "context-03", "images-03.json"


def stage_spec(protocol, stage):
    return next(s for s in protocol["stages"] if s["id"] == stage)


def selected(protocol, environments, stage):
    """Distinct releases for a stage. A release covering several months is measured once."""
    rule = stage_spec(protocol, stage)["releases"]
    if rule == "all":
        return environments
    if rule != "anchor_months":
        raise ValueError(f"unknown release rule {rule}")
    anchors = protocol["calendar"]["anchor_months"]
    return [e for e in environments if e["package"] == CONTROL or any(c[:7] in anchors for c in e["cutoffs"])]


def plan(protocol, environments, stage):
    """Randomized complete blocks: shuffle workloads, then every cell within each workload."""
    spec = stage_spec(protocol, stage)
    chosen = selected(protocol, environments, stage)
    newest = {project: [e["id"] for e in environments if e["package"] == project][-1]
              for project in (*PROJECTS, CONTROL)}
    rng = random.Random(f"{protocol['schedule_seed']}:{stage}")
    jobs = []
    for block in range(1, spec["blocks"] + 1):
        cases = list(protocol["sentinels"])
        rng.shuffle(cases)
        order = 0
        for case in cases:
            cells = [(e, copy_label, condition) for e in chosen
                     for copy_label in ("A", "B") if copy_label == "A" or (
                         spec["duplicate_anchors"] and newest[e["package"]] == e["id"])
                     for condition in spec["runtime_conditions"]]
            rng.shuffle(cells)
            for e, copy_label, condition in cells:
                order += 1
                jobs.append({"suite_id": protocol["suite_id"], "stage": stage, "block": block, "order": order,
                             "case_id": case, "package": e["package"], "version": e["version"],
                             "environment": e["id"], "environment_label": f"{e['id']}-{copy_label}-{condition}",
                             "is_duplicate_anchor": copy_label == "B", "runtime_condition": condition,
                             "scale": spec["scale"], "cutoffs": e["cutoffs"]})
    return jobs


def observe(job, image, fixture, fixture_sha, protocol, cpu, scratch, env):
    """One fresh container and process per observation; returns (worker report, status)."""
    request = request_for(protocol, image, cpu, fixture_sha, "measure", case_id=job["case_id"],
                          runtime_condition=job["runtime_condition"])
    worker = launch_recorded(image["image_id"], fixture, scratch, request,
                    protocol["execution"]["per_worker_timeout_seconds"], env)
    result = (worker.get("results") or [{}])[0]
    status = worker.get("status") or result.get("status", "infrastructure_failure")
    if status == "valid" and (worker.get("version"), result.get("case_id"), result.get("runtime_condition")) != (
            job["version"], job["case_id"], job["runtime_condition"]):
        status = "infrastructure_failure"
    return worker, status


def verify_validation(path, context_sha, images_sha, fixture_sha, scale, needed):
    report = read(path)
    if (report.get("mode"), report.get("status"), report.get("context_sha256"), report.get("images_sha256"),
            report.get("fixture_manifest_sha256"), report.get("scale")) != (
            "validate", "valid", context_sha, images_sha, fixture_sha, scale):
        raise ValueError(f"correctness report does not qualify these images: {path}")
    if not all(report["environments"].get(eid, {}).get("valid") for eid in needed):
        raise ValueError(f"correctness report is missing an environment: {path}")


def verify_approval(execute, approved):
    if not execute or approved != sha256(PROTOCOL):
        raise ValueError("timing blocked: needs --execute and the protocol's current SHA-256")


def verify_prerequisite(root, required):
    if required is None:
        return
    path = Path(root) / f"{required}-run-01" / "summary.json"
    summary = read(path) if path.exists() else {}
    if not summary.get("planned") or summary.get("statuses") != {"valid": summary["planned"]}:
        raise ValueError(f"run and review a complete, valid {required} first")


def run(root, stage, approved, execute, checks=("check-03-tiny", "check-03-standard")):
    verify_approval(execute, approved)
    root, protocol = Path(root), read(PROTOCOL)
    spec = stage_spec(protocol, stage)
    output = root / f"{stage}-run-01"
    if output.exists():
        raise FileExistsError(f"preserve and inspect the existing campaign: {output}")
    verify_prerequisite(root, spec["requires"])
    context, images_path = root / CONTEXT, root / IMAGES
    _, images = verify_images(context, images_path)
    jobs = plan(protocol, read(LOCK)["environments"], stage)
    needed = {j["environment"] for j in jobs}
    hashes = {}
    for scale, name in zip(("tiny", "standard"), checks):
        hashes[scale] = verify_fixture(root / f"fixture-{scale}", protocol, scale)
        verify_validation(root / name / "validation.json", images["context_sha256"], sha256(images_path),
                          hashes[scale], scale, needed)
    env = isolated_podman_env(DATAFRAME_ROOT / "image-context")
    backend = assert_rootless(env)
    for eid in needed:
        if inspect_image(images["images"][eid]["image_id"], env)["Id"] != images["images"][eid]["image_id"]:
            raise ValueError(f"image changed: {eid}")
    cpu = protocol["execution"]["cpu"]
    os.sync()  # pending disk writes would compete with the first runs
    ready = check_readiness([cpu], attempts=6)
    output.mkdir()
    write(output / "manifest.json", {"schema_version": 1, "started_utc": now(), "stage": stage,
                                     "protocol_sha256": sha256(PROTOCOL), "protocol": protocol,
                                     "images_sha256": sha256(images_path), "images": images,
                                     "fixture_manifest_sha256": hashes, "backend": backend, "readiness": ready,
                                     "schedule": jobs})
    statuses = {}
    fixture = root / f"fixture-{spec['scale']}"
    with (output / "runs.jsonl").open("x") as log:
        for number, job in enumerate(jobs, 1):
            image = images["images"][job["environment"]]
            row = {**job, "started_utc": now(), "image_id": image["image_id"], "host_before": system_snapshot([cpu])}
            worker, status = observe(job, image, fixture, hashes[spec["scale"]], protocol, cpu,
                                     output / f"worker-{number:05d}", env)
            row.update(worker=worker, host_after=system_snapshot([cpu]), status=status)
            statuses[status] = statuses.get(status, 0) + 1
            log.write(json.dumps(row, allow_nan=False) + "\n")
            log.flush()
            os.fsync(log.fileno())
            print(f"{number}/{len(jobs)} {job['environment_label']} {job['case_id']} {status}", flush=True)
            if status == "infrastructure_failure":
                break
    write(output / "summary.json", {"completed_utc": now(), "planned": len(jobs), "observed": sum(statuses.values()),
                                    "statuses": statuses, "runs_sha256": sha256(output / "runs.jsonl")})
    if statuses != {"valid": len(jobs)}:
        raise SystemExit(f"campaign incomplete or invalid: {statuses}")
    return output


def smoke(root):
    """Exercise the timed path for the oldest and newest releases, keeping no timings."""
    root, protocol = Path(root), read(PROTOCOL)
    _, images = verify_images(root / CONTEXT, root / IMAGES)
    fixture = root / "fixture-tiny"
    fixture_sha = verify_fixture(fixture, protocol, "tiny")
    env = isolated_podman_env(DATAFRAME_ROOT / "image-context")
    assert_rootless(env)
    cpus = sorted(os.sched_getaffinity(0))
    jobs = [{"environment": eid, "version": images["images"][eid]["version"], "case_id": case["id"],
             "runtime_condition": condition}
            for eid in sorted(endpoints(read(LOCK)["environments"])) for case in protocol["cases"]
            for condition in ("first-use", "hot-runtime")]
    with tempfile.TemporaryDirectory(dir=root, prefix=".smoke-") as scratch:
        def one(item):
            number, job = item
            worker, status = observe(job, images["images"][job["environment"]], fixture, fixture_sha, protocol,
                                     cpus[number % len(cpus)], Path(scratch) / str(number), env)
            result = (worker.get("results") or [{}])[0]
            metrics = result.get("metrics", {})
            complete = metrics.get("wall_ns", 0) > 0 and metrics.get("phase_rss_peak_kernel_hwm_bytes") is not None
            if status != "valid" or not complete:
                print(job, status, worker.get("error") or result.get("error"), metrics.get("phase_rss_hwm_reset"), flush=True)
            return status == "valid" and complete

        with ThreadPoolExecutor(JOBS) as pool:
            passed = sum(pool.map(one, enumerate(jobs)))
    print(f"{passed}/{len(jobs)} timed-path checks passed; all timings discarded")
    return passed == len(jobs)


def per_call(row):
    """Convert phase totals to per-call values, so arms with different repeat counts compare."""
    result = (row["worker"].get("results") or [{}])[0]
    if row["status"] != "valid" or result.get("iterations") == 1:
        return row
    row = copy.deepcopy(row)
    metrics = row["worker"]["results"][0]["metrics"]
    for key in ("wall_ns", "cpu_user_ns", "cpu_system_ns"):
        metrics[key] /= result["iterations"]
    return row


def summarize(path):
    path = Path(path)
    manifest, summary = read(path / "manifest.json"), read(path / "summary.json")
    if sha256(path / "runs.jsonl") != summary["runs_sha256"]:
        raise ValueError("raw observations changed since the campaign finished")
    with (path / "runs.jsonl").open() as log:
        rows = [per_call(json.loads(line)) for line in log]
    report = conditioned_summary(rows, manifest["schedule"])
    return {**report, "units": "times are per call: one call covers a case's whole fixture"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    commands = parser.add_subparsers(dest="command", required=True)
    stages = [s["id"] for s in read(PROTOCOL)["stages"]]
    p = commands.add_parser("plan", help="show a stage's schedule size; runs nothing")
    p.add_argument("stage", choices=stages)
    commands.add_parser("smoke", help="test the timed path and discard the timings")
    p = commands.add_parser("run", help="run an approved timing campaign")
    p.add_argument("stage", choices=stages)
    p.add_argument("--execute", action="store_true")
    p.add_argument("--approve-protocol-sha256", required=True)
    p = commands.add_parser("summary", help="summarize a finished campaign")
    p.add_argument("run_directory", type=Path)
    args = parser.parse_args()
    if args.command == "plan":
        jobs = plan(read(PROTOCOL), read(LOCK)["environments"], args.stage)
        print(json.dumps({"stage": args.stage, "observations": len(jobs),
                          "releases": len({j["environment"] for j in jobs}),
                          "duplicate_anchors": sum(j["is_duplicate_anchor"] for j in jobs),
                          "protocol_sha256": sha256(PROTOCOL)}, indent=2))
    elif args.command == "smoke":
        if not smoke(args.root):
            raise SystemExit(1)
    elif args.command == "run":
        print(run(args.root, args.stage, args.approve_protocol_sha256, args.execute))
    else:
        print(json.dumps(summarize(args.run_directory), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
