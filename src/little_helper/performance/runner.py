"""Local feasibility benchmark orchestration; releases execute independently."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import random
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .. import paths

WORKER = Path(__file__).with_name("worker.py")
DEFAULT_SUITE = paths.config_dir() / "benchmarks" / "pilot.json"
TASKS = {"numpy": {"filter_reduce", "matmul"},
         "polars": {"filter_group", "filter_top"},
         "pandas": {"filter_group", "filter_top"},
         "duckdb": {"filter_group", "filter_top"}}


def utc():
    return datetime.now(timezone.utc).isoformat()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(Path(path).read_text())


def write(path, data):
    with path.open("x") as f:
        json.dump(data, f, indent=2, allow_nan=False)
        f.write("\n")


def safe_id(value):
    return isinstance(value, str) and bool(value) and all(c.isascii() and (c.isalnum() or c in "-_.") for c in value)


def validate_suite(suite):
    if suite.get("schema_version") != 1 or not safe_id(suite.get("suite_id")):
        raise ValueError("unsupported suite schema or invalid suite ID")
    if type(suite.get("seed")) is not int or not suite.get("cases"):
        raise ValueError("suite requires an integer seed and cases")
    seen = set()
    for c in suite["cases"]:
        if not safe_id(c.get("id")) or c["id"] in seen:
            raise ValueError("case IDs must be unique and safe")
        seen.add(c["id"])
        if c.get("task") not in TASKS.get(c.get("project"), set()):
            raise ValueError(f"unsupported task for {c['id']}")
        required = ("size",) if c["task"] == "matmul" else ("rows", "groups")
        for key in required + (("limit",) if c["task"] == "filter_top" else ()):
            if type(c.get(key)) is not int or c[key] <= 0:
                raise ValueError(f"{c['id']}: {key} must be a positive integer")
    return suite


def validate_envs(data, base):
    if data.get("schema_version") != 1 or not data.get("environments"):
        raise ValueError("environments must be a nonempty schema-version 1 manifest")
    seen = set()
    result = []
    for e in data["environments"]:
        if not safe_id(e.get("id")) or e["id"] in seen:
            raise ValueError("environment IDs must be unique and safe")
        seen.add(e["id"])
        if e.get("project") not in TASKS or not isinstance(e.get("version"), str) or not e["version"]:
            raise ValueError(f"invalid project or release in {e['id']}")
        if not isinstance(e.get("python"), str):
            raise ValueError(f"missing interpreter for {e['id']}")
        p = Path(e["python"]).expanduser()
        if not p.is_absolute():
            p = base / p
        # Do not resolve symlinks: venv launchers need their own pyvenv.cfg.
        result.append({**e, "python": str(p.absolute())})
    return result


def text_file(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def topology():
    by_core = {}
    for cpu in sorted(os.sched_getaffinity(0)):
        base = f"/sys/devices/system/cpu/cpu{cpu}/topology"
        key = (text_file(f"{base}/physical_package_id"), text_file(f"{base}/core_id"))
        if None in key:
            key = ("unknown", str(cpu))
        by_core.setdefault(key, []).append(cpu)
    return list(by_core.values())


def select_cpus(count, explicit=None):
    allowed = set(os.sched_getaffinity(0))
    if explicit:
        cpus = [int(c) for c in explicit.split(",")]
        if not cpus or len(cpus) != count or len(set(cpus)) != len(cpus) or not set(cpus) <= allowed:
            raise ValueError("CPU list must contain the requested number of distinct allowed CPU IDs")
        return cpus
    first = [c[0] for c in topology()]
    if not 1 <= count <= len(first):
        raise ValueError("threads exceeds available distinct physical core groups")
    # Avoid SMT siblings by default.
    return first[:count]


def host_snapshot(cpus):
    cpuinfo = text_file("/proc/cpuinfo") or ""
    first = dict(tuple(p.strip() for p in line.split(":", 1)) for line in cpuinfo.split("\n\n")[0].splitlines() if ":" in line)
    return {"timestamp": utc(), "os": platform.platform(), "kernel": platform.release(),
            "machine": platform.machine(), "cpu_model": first.get("model name"),
            "cpu_flags": (first.get("flags") or first.get("Features") or "").split(),
            "microcode": first.get("microcode"), "core_groups": topology(),
            "cpus": cpus, "governors": {str(c): text_file(f"/sys/devices/system/cpu/cpu{c}/cpufreq/scaling_governor") for c in cpus},
            "frequencies_khz": {str(c): text_file(f"/sys/devices/system/cpu/cpu{c}/cpufreq/scaling_cur_freq") for c in cpus},
            "meminfo": {line.split(":")[0]: line.split(":")[1].strip() for line in (text_file("/proc/meminfo") or "").splitlines()
                        if line.split(":")[0] in {"MemTotal", "MemAvailable", "SwapTotal", "SwapFree"}},
            "loadavg": list(os.getloadavg()), "perf_event_paranoid": text_file("/proc/sys/kernel/perf_event_paranoid")}


def cpu_ticks():
    out = {}
    for line in (text_file("/proc/stat") or "").splitlines():
        fields = line.split()
        if fields and fields[0].startswith("cpu") and fields[0][3:].isdigit():
            # Linux user/nice already include guest/guest_nice, so use first 8.
            ticks = list(map(int, fields[1:9]))
            out[int(fields[0][3:])] = (sum(ticks), ticks[3] + ticks[4])
    return out


def readiness(cpus, sample_seconds):
    info = host_snapshot(cpus)
    if sample_seconds < 0:
        raise ValueError("sample duration must be nonnegative")
    if sample_seconds:
        before = cpu_ticks()
        time.sleep(sample_seconds)
        after = cpu_ticks()
        utilization = {}
        for cpu in sorted(set(before) & set(after)):
            total = after[cpu][0] - before[cpu][0]
            idle = after[cpu][1] - before[cpu][1]
            utilization[str(cpu)] = (1 - idle / total) if total > 0 else None
        info["cpu_busy_fraction"] = utilization
        info["sample_seconds"] = sample_seconds
        info["timestamp_end"] = utc()
    info["note"] = "Advisory snapshot only; includes unrelated tasks and does not reserve CPUs."
    return info


def schedule(suite, envs, blocks, seed, projects=None):
    cells = [(case, env) for case in suite["cases"] for env in envs
             if env["project"] == case["project"] and (not projects or case["project"] in projects)]
    rng = random.Random(seed)
    for block in range(blocks):
        shuffled = cells.copy()
        rng.shuffle(shuffled)
        for order, (case, env) in enumerate(shuffled):
            yield block, order, case, env


def child_env(home, threads):
    # Do not propagate credentials, Python path, allocator or dynamic loader overrides.
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home),
           "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
           "TZ": "UTC"}
    for key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "BLIS_NUM_THREADS",
                "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS", "POLARS_MAX_THREADS"):
        env[key] = str(threads)
    return env


def execute(case, env, request, run_dir, timeout):
    python = Path(env["python"])
    if not python.is_file():
        return {"status": "environment_unavailable", "error": "interpreter does not exist"}
    with tempfile.TemporaryDirectory(prefix="worker-", dir=run_dir) as dest:
        temp = Path(dest)
        output = temp / "result.json"
        try:
            proc = subprocess.run([str(python), "-I", "-B", str(WORKER), str(output)],
                                  input=json.dumps(request), text=True, capture_output=True,
                                  cwd=temp, env=child_env(temp, len(request["cpus"])), timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            return {"status": "timeout", "error": f"worker exceeded {timeout}s", "stderr": str(exc.stderr or "")}
        except OSError as exc:
            return {"status": "environment_unavailable", "error": str(exc)}
        if proc.returncode != 0 or not output.exists():
            return {"status": "worker_failure", "error": f"exit {proc.returncode}",
                    "stdout": proc.stdout, "stderr": proc.stderr}
        try:
            data = read(output)
        except (OSError, ValueError) as exc:
            return {"status": "worker_failure", "error": f"invalid worker result: {exc}",
                    "stdout": proc.stdout, "stderr": proc.stderr}
        if proc.stdout or proc.stderr:
            data.update(stdout=proc.stdout, stderr=proc.stderr)
        return data


def summarize(rows):
    cells = {}
    for row in rows:
        key = (row["case_id"], row["environment_id"])
        cells.setdefault(key, []).append(row)
    out = []
    for (case, env), observations in sorted(cells.items()):
        good = [r for r in observations if r["status"] == "valid"]
        seconds = [r["metrics"]["wall_ns"] / 1e9 for r in good]
        mean = statistics.mean(seconds) if seconds else None
        out.append({"case_id": case, "environment_id": env, "version": observations[0]["version"],
                    "n": len(observations), "valid": len(good),
                    "median_seconds": statistics.median(seconds) if seconds else None,
                    "cv": statistics.stdev(seconds) / mean if len(seconds) > 1 and mean else None,
                    "statuses": {s: sum(r["status"] == s for r in observations)
                                 for s in sorted({r["status"] for r in observations})},
                    "input_hashes": sorted({r["input_sha256"] for r in good}),
                    "output_hashes": sorted({r["output_sha256"] for r in good})})
    return out


def report(rows):
    print(f"{'case':30} {'environment':25} {'valid':>7} {'median ms':>12} {'CV':>8}")
    for row in summarize(rows):
        median = row["median_seconds"]
        cv = row["cv"]
        print(f"{row['case_id']:30} {row['environment_id']:25} {row['valid']:3}/{row['n']:<3} "
              f"{f'{median * 1000:.3f}' if median is not None else '-':>12} "
              f"{f'{cv:.1%}' if cv is not None else '-':>8}")
    print("\nExploratory timings only; CV is across independent process runs.")


def run_campaign(args):
    suite_path = Path(args.suite)
    env_path = Path(args.environments)
    suite = validate_suite(read(suite_path))
    envs = validate_envs(read(env_path), env_path.absolute().parent)
    cpus = select_cpus(args.threads, args.cpus)
    if args.blocks < 1 or args.warmups < 0 or args.timeout <= 0:
        raise ValueError("blocks and timeout must be positive; warmups nonnegative")
    suite_projects = {c["project"] for c in suite["cases"]}
    selected_projects = set(args.project or suite_projects)
    if not selected_projects <= suite_projects:
        raise ValueError("requested project is not in the suite")
    missing_envs = selected_projects - {e["project"] for e in envs}
    if missing_envs:
        raise ValueError(f"missing environments for: {', '.join(sorted(missing_envs))}; use --project for partial runs")
    jobs = list(schedule(suite, envs, args.blocks, args.seed, args.project))
    if not jobs:
        raise ValueError("no matching case/environment cells")
    print(f"{len(jobs)} independent worker invocations; affinity {cpus}; {args.warmups} warmup(s) each.")
    if args.dry_run:
        for block, order, case, env in jobs:
            print(block + 1, order + 1, case["id"], env["id"], env["version"])
        return
    root = Path(args.output_dir) if args.output_dir else paths.raw_dir("performance")
    run_dir = root / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:10])
    run_dir.mkdir(parents=True, exist_ok=False)
    manifest = {"schema_version": 1, "run_id": run_dir.name, "started_at": utc(),
                "purpose": "development feasibility, not production-grade isolated timing",
                "suite": suite, "suite_sha256": sha(suite_path), "worker_sha256": sha(WORKER),
                "runner_sha256": sha(Path(__file__)), "environments": envs,
                "environment_manifest_sha256": sha(env_path), "host": host_snapshot(cpus),
                "config": {"blocks": args.blocks, "warmups": args.warmups, "timeout_seconds": args.timeout,
                           "schedule_seed": args.seed, "projects": args.project,
                           "planned_worker_invocations": len(jobs), "threads": args.threads,
                           "cache_state": "warm-in-memory", "isolation": "process/venv; not container/network isolation"},
                "schedule": [{"block": b, "order": o, "case_id": c["id"], "environment_id": e["id"]} for b, o, c, e in jobs]}
    write(run_dir / "manifest.json", manifest)
    print(f"Raw output: {run_dir}", flush=True)
    rows = []
    validated_hashes = {}
    with (run_dir / "runs.jsonl").open("x") as f:
        for idx, (block, order, case, env) in enumerate(jobs):
            request = {"case": case, "seed": suite["seed"], "cpus": cpus,
                       "warmups": args.warmups, "expected_version": env["version"]}
            start = time.perf_counter()
            row = {"block": block, "order": order, "case_id": case["id"], "project": case["project"],
                   "environment_id": env["id"], "version": env["version"], "started_at": utc(),
                   "host_before": host_snapshot(cpus)}
            row.update(execute(case, env, request, run_dir, args.timeout))
            row["worker_seconds"] = time.perf_counter() - start
            row["host_after"] = host_snapshot(cpus)
            if row["status"] == "valid":
                hashes = (row["input_sha256"], row["output_sha256"])
                previous = validated_hashes.setdefault(case["id"], hashes)
                if previous != hashes:
                    row.update(status="noncomparable_output", error="validated input/output hash differs from first valid case observation")
            rows.append(row)
            f.write(json.dumps(row, allow_nan=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
            print(f"[{idx + 1}/{len(jobs)}] {case['id']} {env['id']}: {row['status']}", flush=True)
    write(run_dir / "summary.json", {"finished_at": utc(), "runs_sha256": sha(run_dir / "runs.jsonl"),
                                      "host_end": host_snapshot(cpus), "cells": summarize(rows)})
    report(rows)
    if any(r["status"] != "valid" for r in rows):
        raise SystemExit(1)


def add_parser(sub):
    p = sub.add_parser("bench", help="independent longitudinal performance feasibility harness")
    commands = p.add_subparsers(dest="bench_cmd", required=True)
    d = commands.add_parser("doctor", help="read-only machine readiness snapshot")
    d.add_argument("--threads", type=int, default=1)
    d.add_argument("--cpus", help="comma-separated CPU affinity")
    d.add_argument("--sample-seconds", type=float, default=1)
    d.set_defaults(fn=lambda a: print(json.dumps(readiness(select_cpus(a.threads, a.cpus), a.sample_seconds), indent=2)))
    from .envs import add_prepare_parser
    add_prepare_parser(commands)
    from .releases import add_catalog_parser
    add_catalog_parser(commands)
    from .lock_candidates import add_lock_parser
    add_lock_parser(commands)
    from .dataframe_plan import add_dataframe_plan_parser
    add_dataframe_plan_parser(commands)
    from .df_backend import add_dataframe_backend_parser
    add_dataframe_backend_parser(commands)
    from .df_summary import add_summary_parser
    add_summary_parser(commands)
    r = commands.add_parser("run", help="run a fixed workload matrix against explicit interpreter environments")
    r.add_argument("--suite", default=str(DEFAULT_SUITE))
    r.add_argument("--environments", required=True, help="local JSON environment manifest")
    r.add_argument("--blocks", type=int, default=3)
    r.add_argument("--warmups", type=int, default=1)
    r.add_argument("--threads", type=int, default=1)
    r.add_argument("--cpus", help="comma-separated CPU affinity")
    r.add_argument("--timeout", type=float, default=120)
    r.add_argument("--seed", type=int, default=423, help="schedule randomization seed")
    r.add_argument("--project", action="append", choices=sorted(TASKS), help="limit to project(s)")
    r.add_argument("--output-dir", help="default: LH_DATA_DIR/raw/performance")
    r.add_argument("--dry-run", action="store_true")
    r.set_defaults(fn=run_campaign)
    s = commands.add_parser("summary", help="summarize raw JSONL (including incomplete campaigns)")
    s.add_argument("run_dir")
    s.set_defaults(fn=lambda a: report([json.loads(line) for line in (Path(a.run_dir) / "runs.jsonl").read_text().splitlines()]))
