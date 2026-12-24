"""Native macOS cohort: locks, environments, untimed checks, gates, runs, report.

Follows the desktop's protocols and schedules exactly, minus the releases and cases
macOS cannot run. Only `run` keeps timings; it needs --execute, the Mac protocol's
current digest, matching correctness reports and a ready machine.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import platform
import re
import shutil
import statistics
import subprocess
import tempfile
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .. import paths
from . import dataframe_plan, serialization_campaign
from .adapter_profile_catalog import duckdb_profile, polars_profile
from .df_adapter_profiles import PROFILES
from .df_artifacts import acquire, sha256
from .df_backend import now, read, request_for as dataframe_request, valid_case_results, verify_fixture, write
from .df_summary import observation, summary_from_path
from .mac_lock import MARKERS, build, mac_rank
from .serialization_backend import verify_fixture as verify_json_fixture
from .serialization_cases import write_fixture

HERE = Path(__file__).parent
BENCHMARKS = paths.REPO / "config" / "benchmarks"
CONFIG = BENCHMARKS / "macbook-air-m4"
PROTOCOL = CONFIG / "protocol.json"
DIGESTS = BENCHMARKS / "desktop-fixture-digests.json"
ROOT = paths.data_dir() / "benchmark-local" / "macbook-air-m4"
DESKTOP_LOCKS = {"dataframe": BENCHMARKS / "dataframe-monthly" / "wheel-lock-candidates.json",
                 "serialization": BENCHMARKS / "serialization-pilot" / "wheel-lock.json"}
LOCKS = {suite: CONFIG / f"{suite}-wheel-lock.json" for suite in DESKTOP_LOCKS}
MODULES = ("df_contract.py", "df_adapters.py", "df_adapter_profiles.py", "df_cache.py", "df_metrics.py", "df_worker.py",
           "serialization_cases.py", "serialization_validate.py", "serialization_worker.py", "mac_metrics.py", "mac_worker.py")
THREAD_VARIABLES = ("POLARS_MAX_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS",
                    "BLIS_NUM_THREADS", "NUMEXPR_NUM_THREADS", "ARROW_NUM_THREADS", "VECLIB_MAXIMUM_THREADS")
CHECK_JOBS = 4  # untimed work only; timed workers run one at a time
LAUNCH = "import sys; sys.path.insert(0, sys.argv[1]); from little_helper.performance.mac_worker import entry; entry()"


def suite_of(stage):
    return "serialization" if stage["follows"] == "serialization-pilot" else "dataframe"


def load_protocol():
    protocol = read(PROTOCOL)
    for name, source in protocol["follows"].items():
        if sha256(BENCHMARKS / source["path"]) != source["sha256"]:
            raise ValueError(f"desktop protocol changed: {name}")
    return protocol


def load_lock(suite):
    lock = read(LOCKS[suite])
    if lock["desktop_lock_sha256"] != sha256(DESKTOP_LOCKS[suite]):
        raise ValueError(f"desktop {suite} lock changed since the Mac lock was made")
    return lock


def stage_spec(protocol, stage_id):
    return next(s for s in protocol["stages"] if s["id"] == stage_id)


# --- environments -----------------------------------------------------------

def interpreter(root):
    return next((root / "python").glob("cpython-3.11.16-*/bin/python3.11"))


def installed_records(python, root):
    """RECORD digest of every installed distribution; pins the files the wheel promised."""
    site = python.parents[1] / "lib/python3.11/site-packages"
    return {p.parent.name: sha256(p) for p in sorted(site.glob("*.dist-info/RECORD"))}


def verify_installed(python):
    """Every hashed file an installed RECORD lists still has that hash."""
    import base64
    import csv
    import hashlib
    site = python.parents[1] / "lib/python3.11/site-packages"
    count = 0
    for record in site.glob("*.dist-info/RECORD"):
        with record.open(newline="") as handle:
            for name, digest, _size in csv.reader(handle):
                if not digest:
                    continue
                algorithm, expected = digest.split("=", 1)
                with (site / name).open("rb") as f:
                    actual = hashlib.file_digest(f, algorithm).digest()
                if base64.urlsafe_b64encode(actual).decode().rstrip("=") != expected:
                    raise ValueError(f"installed file differs from its wheel: {site / name}")
                count += 1
    return count


def prepare(root):
    """Install each release offline from verified wheels into its own environment."""
    base = interpreter(root)
    # A private cache lets APFS share identical files between environments without copying them.
    env = {**os.environ, "UV_CACHE_DIR": str(root / "uv-cache"), "UV_LINK_MODE": "clone", "UV_OFFLINE": "1"}

    def one(item):
        suite, e = item
        target = root / suite / "envs" / e["id"]
        python = target / "bin/python"
        if not target.exists():
            building = target.with_name(f".building-{e['id']}")
            shutil.rmtree(building, ignore_errors=True)
            subprocess.run(["uv", "venv", "--quiet", "--no-project", "--relocatable", "--python", str(base), str(building)],
                           check=True, env=env)
            if e["artifacts"]:
                requirements = building / "requirements.txt"
                requirements.write_text("".join(
                    f"{a['package']} @ {(root / suite / 'wheels' / a['filename']).resolve().as_uri()} --hash=sha256:{a['sha256']}\n"
                    for a in e["artifacts"]))
                subprocess.run(["uv", "pip", "install", "--quiet", "--no-index", "--no-deps", "--require-hashes",
                                "--python", str(building / "bin/python"), "-r", str(requirements)], check=True, env=env)
            building.rename(target)
        files = verify_installed(python)
        return suite, e["id"], {"package": e["package"], "version": e["version"], "pins": e["pins"],
                                "wheels": {a["filename"]: a["sha256"] for a in e["artifacts"]},
                                "records": installed_records(python, root), "verified_files": files}

    items = [(suite, e) for suite in LOCKS for e in load_lock(suite)["environments"]]
    result = {suite: {} for suite in LOCKS}
    with ThreadPoolExecutor(CHECK_JOBS) as pool:
        for suite, eid, record in pool.map(one, items):
            result[suite][eid] = record
    details = json.loads(subprocess.check_output([str(base), "-I", "-c", (
        "import json,platform,sys,sysconfig;print(json.dumps({'version':sys.version,'compiler':platform.python_compiler(),"
        "'machine':platform.machine(),'cflags':sysconfig.get_config_var('CFLAGS')}))")], text=True))
    details["source"] = "python-build-standalone via uv python install 3.11.16"
    details["binary_sha256"] = sha256(base.resolve())
    for suite, environments in result.items():
        path = root / suite / "environments.json"
        path.unlink(missing_ok=True)  # derived entirely from the lock and the files just verified
        write(path, {"schema_version": 1, "lock_sha256": sha256(LOCKS[suite]), "python": details,
                     "environments": environments})
        print(f"{suite}: {len(environments)} environments, "
              f"{sum(e['verified_files'] for e in environments.values()):,} installed files verified")


def load_environments(root, suite):
    data = read(root / suite / "environments.json")
    if data["lock_sha256"] != sha256(LOCKS[suite]):
        raise ValueError(f"{suite} environments were prepared from another lock")
    for eid, e in data["environments"].items():
        if installed_records(root / suite / "envs" / eid / "bin/python", root) != e["records"]:
            raise ValueError(f"environment changed since it was verified: {eid}")
    return data["environments"]


def check_profiles(root):
    """Mac wheels must expose the same Python API the desktop adapters were derived from."""
    sources, different = {}, []
    for e in load_lock("dataframe")["environments"]:
        project, version = e["package"], e["version"]
        focal = next(a for a in e["artifacts"] if a["package"] == project)
        wheel = root / "dataframe" / "wheels" / focal["filename"]
        profile = {"polars": polars_profile, "duckdb": duckdb_profile}.get(project, lambda _: {})(wheel)
        if profile != PROFILES[project].get(version):
            different.append(e["id"])
        sources.setdefault(project, {})[version] = focal["sha256"]
    output = CONFIG / "adapter-profile-check.json"
    output.unlink(missing_ok=True)
    write(output, {"schema_version": 1, "status": "different" if different else "identical_to_desktop_profiles",
                   "desktop_profiles_sha256": sha256(HERE / "df_adapter_profiles.py"), "different": different,
                   "mac_wheel_sha256": sources})
    print(f"{sum(map(len, sources.values()))} adapter profiles compared; different: {different or 'none'}")
    if different:
        raise SystemExit(1)


# --- fixtures ---------------------------------------------------------------

def fixture_path(root, suite, scale):
    return root / suite / f"fixture-{scale}"


def make_fixture(root, suite, scale):
    path = fixture_path(root, suite, scale)
    if not path.exists():
        if suite == "serialization":
            protocol = read(BENCHMARKS / "serialization-pilot" / "protocol.json")
            write_fixture(path, protocol["scales"][scale], protocol["fixture_seed"])
        else:
            rows, dimensions = {"tiny": (1000, 50), "1m": (1_000_000, 250_000)}[scale]
            generator = root / "dataframe" / "envs" / load_lock("dataframe")["environments"][0]["id"] / "bin/python"
            subprocess.run([str(generator), "-E", "-s", "-B", str(HERE / "df_dataset.py"), "--output", str(path),
                            "--rows", str(rows), "--dimensions", str(dimensions)], check=True)
    return compare_fixture(path, suite, scale)


def compare_fixture(path, suite, scale):
    """Names of data files or reference results that differ from the desktop's."""
    desktop, mine = read(DIGESTS)["fixtures"][f"{suite}-{scale}"], read(path / "manifest.json")
    names = set(desktop["files"]) | (set(mine["files"]) if suite == "dataframe" else {f["file"] for f in mine["files"].values()})
    different = [n for n in sorted(names) if not (path / n).is_file()
                 or sha256(path / n) != desktop["files"].get(n, {}).get("sha256")]
    if desktop.get("manifest_sha256", sha256(path / "manifest.json")) != sha256(path / "manifest.json"):
        different.append("manifest.json")
    if "reference" in desktop:
        different += [f"reference:{c}" for c in desktop["reference"] if desktop["reference"][c] != mine["reference"].get(c)]
    return different


def verified_fixture(root, suite, scale):
    path = fixture_path(root, suite, scale)
    different = compare_fixture(path, suite, scale)
    if different:
        raise ValueError(f"{suite} {scale} fixture differs from the desktop's: {different}")
    if suite == "dataframe":
        return verify_fixture(path)[1]
    return verify_json_fixture(path, read(BENCHMARKS / "serialization-pilot" / "protocol.json"), scale)


# --- isolated workers -------------------------------------------------------

def stage_app(root):
    """Copy of the worker code, named by content, so a run cannot see later edits."""
    sources = {f"little_helper/performance/{m}": HERE / m for m in MODULES}
    sources["protocol.json"] = BENCHMARKS / "serialization-pilot" / "protocol.json"
    files = {name: sha256(path) for name, path in sources.items()}
    import hashlib
    digest = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    app = root / "apps" / digest[:16]
    if not app.exists():
        building = Path(tempfile.mkdtemp(dir=root, prefix=".app-"))
        (building / "little_helper/performance").mkdir(parents=True)
        for package in ("little_helper", "little_helper/performance"):
            (building / package / "__init__.py").write_text("")
        for name, source in sources.items():
            shutil.copy2(source, building / name)
        app.parent.mkdir(exist_ok=True)
        try:
            building.rename(app)
        except OSError:  # another check staged the same content first; verified below
            shutil.rmtree(building)
    if {name: sha256(app / name) for name in files} != files:
        raise ValueError(f"staged worker code was modified: {app}")
    return app, digest


def sandbox_profile(readable, scratch):
    """No network, no writes outside scratch, and no reads of the rest of the home folder."""
    def quoted(path):
        return json.dumps(str(Path(path).resolve()))
    return "\n".join(["(version 1)", "(allow default)", "(deny network*)", "(deny file-write*)",
                      f'(allow file-write* (subpath {quoted(scratch)}) (literal "/dev/null"))',
                      f"(deny file-read-data (subpath {quoted(Path.home())}))",
                      *(f"(allow file-read-data (subpath {quoted(p)}))" for p in (*readable, scratch))])


def launch(root, app, suite, eid, fixture, scratch, request, timeout):
    scratch.mkdir(parents=True, exist_ok=False)
    scratch, fixture = scratch.resolve(), fixture.resolve()
    environment = (root / suite / "envs" / eid).resolve()
    request = {**request, "suite": suite, "fixture": str(fixture), "scratch": str(scratch)}
    profile = sandbox_profile((environment, interpreter(root).resolve().parents[1], app, fixture), scratch)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(scratch), "TMPDIR": str(scratch), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
           "TZ": "UTC", **{k: str(request["threads"]) for k in THREAD_VARIABLES}}
    measured = request["mode"] == "measure"
    if measured:
        env["LH_BENCH_AUTHORIZE_TIMING"] = "1"
    started = time.monotonic_ns()
    data = None
    with (scratch / "stdout.log").open("wb") as out, (scratch / "stderr.log").open("wb") as err:
        try:
            code = subprocess.run(["/usr/bin/sandbox-exec", "-p", profile, str(environment / "bin/python"), "-I", "-B",
                                   "-c", LAUNCH, str(app.resolve())], input=json.dumps(request).encode(), stdout=out, stderr=err,
                                  cwd=scratch, env=env, timeout=timeout).returncode
        except subprocess.TimeoutExpired:
            code, data = None, {"status": "timeout", "error": f"worker exceeded {timeout}s"}
    if data is None:
        try:
            data = read(scratch / "result.json")
        except (OSError, ValueError) as exc:
            data = {"status": "worker_failure", "error": f"exit {code}; {type(exc).__name__}: {exc}",
                    "stderr_tail": (scratch / "stderr.log").read_text(errors="replace")[-3000:]}
    data["exit_status"] = code
    if measured:
        data["worker_total_ns"] = time.monotonic_ns() - started
    return data


# --- plans and requests -----------------------------------------------------

def plan(protocol, stage):
    """The desktop's own randomized schedule with unavailable releases and cases removed."""
    source = BENCHMARKS / protocol["follows"][stage["follows"]]["path"]
    suite = suite_of(stage)
    if suite == "serialization":
        jobs = serialization_campaign.plan(read(source), read(DESKTOP_LOCKS[suite])["environments"], stage["desktop_stage"])
    else:
        jobs = [{**j, "environment": f"{j['package']}-{j['version']}"}
                for j in dataframe_plan.plan(*dataframe_plan.load_protocol(source), stage["desktop_stage"])]
    available = {e["id"] for e in load_lock(suite)["environments"]}
    kept = [j for j in jobs if j["environment"] in available and j["case_id"] not in protocol["excluded_cases"]]
    return [{**j, "stage": stage["id"], "desktop_stage": stage["desktop_stage"]} for j in kept], len(jobs)


def make_request(protocol, stage, environment, fixture_sha, mode, cases, job=None):
    """The desktop's request, minus limits macOS cannot enforce."""
    source = read(BENCHMARKS / protocol["follows"][stage["follows"]]["path"])
    if suite_of(stage) == "serialization":
        request = {"mode": mode, "project": environment["package"], "version": environment["version"], "threads": 1,
                   "cpus": None, "fixture_manifest_sha256": fixture_sha}
        if job:
            request.update(case_id=job["case_id"], runtime_condition=job["runtime_condition"])
        return request, source["execution"]["per_worker_timeout_seconds"]
    spec = next(s for s in source["stages"] if s["id"] == stage["desktop_stage"])
    if spec["threads"] != 1:
        raise ValueError("only single-thread stages are planned for this machine")
    request = dataframe_request(source, environment, [0], fixture_sha, cases, mode, job["cache"] if job else None,
                                stage=spec, condition=(job or {}).get("runtime_condition"))
    for unenforced in ("cpu_binding", "memory_cap_bytes", "swap_cap_bytes", "pids_limit"):
        del request[unenforced]
    return {**request, "cpus": None}, source["execution"]["per_worker_timeout_seconds"]


def outcome(suite, job, worker):
    result = (worker.get("results") or [{}])[0]
    status = worker.get("status") or result.get("status", "infrastructure_failure")
    if status != "valid":
        return status
    condition = job.get("runtime_condition")
    if (worker["project"], worker["version"], result["case_id"], result.get("runtime_condition")) != (
            job["package"], job["version"], job["case_id"], condition):
        return "infrastructure_failure"
    if suite == "dataframe":
        cache = result.get("cache_state_before") or {}
        if not cache.get("verified") or cache.get("state") != job["cache"]:
            return "infrastructure_failure"
    return status


# --- untimed checks ---------------------------------------------------------

def stage_cells(jobs):
    cells = defaultdict(set)
    for job in jobs:
        cells[job["environment"]].add(job["case_id"])
    return {eid: sorted(cases) for eid, cases in sorted(cells.items())}


def identity(root, suite, app_digest, fixture_sha):
    return {"protocol_sha256": sha256(PROTOCOL), "lock_sha256": sha256(LOCKS[suite]), "app_sha256": app_digest,
            "environments_sha256": sha256(root / suite / "environments.json"), "fixture_manifest_sha256": fixture_sha}


def check_path(root, stage, scale):
    return root / "checks" / f"{stage['id']}-{scale}"


def check(root, stage_id, scale):
    """Untimed correctness of every planned release and case. Failures are kept."""
    protocol = load_protocol()
    stage = stage_spec(protocol, stage_id)
    suite = suite_of(stage)
    app, digest = stage_app(root)
    environments = load_environments(root, suite)
    fixture_sha = verified_fixture(root, suite, scale)
    cells = stage_cells(plan(protocol, stage)[0])
    source = read(BENCHMARKS / protocol["follows"][stage["follows"]]["path"])
    all_json_cases = [c["id"] for c in source["cases"]]
    output = check_path(root, stage, scale)
    if output.exists():  # keep earlier evidence, valid or not
        output.rename(output.with_name(f"{output.name}-superseded-{time.strftime('%Y%m%dT%H%M%S')}"))
    output.mkdir(parents=True)

    def one(item):
        eid, cases = item
        request, _ = make_request(protocol, stage, environments[eid], fixture_sha, "validate", cases)
        data = launch(root, app, suite, eid, fixture_path(root, suite, scale), output / eid, request, 900)
        if suite == "serialization":
            count = len(all_json_cases)
            valid = data.get("status") == "contract_checks_only_not_timing_authorization" and (
                [(c["id"], c["status"]) for c in data["cases"]] == [(c, "valid") for c in all_json_cases])
        else:
            conditions = request.get("runtime_conditions")
            count = len(cases) * len(conditions or [None])
            valid = valid_case_results(data, cases, conditions, request.get("case_caches"))
        if not valid:
            problems = [r for r in data.get("results", data.get("cases", [])) if r.get("status") != "valid"]
            print(f"FAILED {eid}: {data.get('error') or [(p.get('case_id', p.get('id')), p.get('error', p.get('status'))) for p in problems]}", flush=True)
        return eid, {"valid": valid, "checks": count, **data}

    with ThreadPoolExecutor(CHECK_JOBS) as pool:
        results = dict(pool.map(one, cells.items()))
    valid = all(r["valid"] for r in results.values())
    write(output / "validation.json", {"schema_version": 1, "status": "valid" if valid else "failed", "stage": stage_id,
                                       "scale": scale, "cells": cells, "completed_utc": now(),
                                       **identity(root, suite, digest, fixture_sha), "results": results})
    passed = sum(r["checks"] for r in results.values() if r["valid"])
    print(f"{stage_id} {scale}: {sum(r['valid'] for r in results.values())}/{len(results)} releases valid, "
          f"{passed}/{sum(r['checks'] for r in results.values())} checks (untimed)")
    return valid


def verify_check(root, stage, scale, expected, cells):
    path = check_path(root, stage, scale) / "validation.json"
    report = read(path) if path.exists() else {}
    if report.get("status") != "valid" or report.get("cells") != cells or any(report.get(k) != v for k, v in expected.items()):
        raise ValueError(f"no valid correctness report for these exact inputs: {path}")


def smoke(root):
    """Exercise the timed path on tiny inputs for the oldest and newest releases; discard timings."""
    protocol = load_protocol()
    app, _ = stage_app(root)
    passed = total = 0
    with tempfile.TemporaryDirectory(dir=root, prefix=".smoke-") as folder:
        for stage in protocol["stages"]:
            suite = suite_of(stage)
            environments, fixture_sha = load_environments(root, suite), verified_fixture(root, suite, "tiny")
            order = [e["id"] for e in load_lock(suite)["environments"]]
            groups = defaultdict(list)
            jobs = {(j["environment"], j["case_id"], j.get("runtime_condition")): j for j in plan(protocol, stage)[0]}
            for eid in sorted({j["environment"] for j in jobs.values()}, key=order.index):
                groups[environments[eid]["package"]].append(eid)
            ends = {eid for ids in groups.values() for eid in (ids[0], ids[-1])}

            def one(item):
                key, job = item
                request, timeout = make_request(protocol, stage, environments[key[0]], fixture_sha, "measure", [key[1]], job)
                worker = launch(root, app, suite, key[0], fixture_path(root, suite, "tiny"),
                                Path(folder) / stage["id"] / "-".join(map(str, key)), request, timeout)
                status = outcome(suite, job, worker)
                metrics = (worker.get("results") or [{}])[0].get("metrics") or {}
                ok = status == "valid" and metrics["wall_ns"] > 0 and metrics["instructions"] > 0
                if not ok:
                    print(key, status, worker.get("error") or (worker.get("results") or [{}])[0].get("error"))
                return ok
            with ThreadPoolExecutor(CHECK_JOBS) as pool:
                results = list(pool.map(one, [(k, j) for k, j in jobs.items() if k[0] in ends]))
            passed, total = passed + sum(results), total + len(results)
    print(f"{passed}/{total} timed-path checks passed; all timings discarded")
    return passed == total


# --- machine state ----------------------------------------------------------

def output_of(*command):
    return subprocess.run(command, capture_output=True, text=True, check=True).stdout


def parse_vm_stat(text):
    page = int(re.search(r"page size of (\d+) bytes", text)[1])
    values = {k.strip('"'): int(v) for k, v in re.findall(r"^(.+?):\s+(\d+)\.?\s*$", text, re.M)}
    free = sum(values[k] for k in ("Pages free", "Pages inactive", "Pages speculative"))
    return {"available_gib": free * page / 2**30, "swapins": values["Swapins"], "swapouts": values["Swapouts"]}


def parse_idle(text):
    return float(re.findall(r"([\d.]+)% idle", text)[-1]) / 100  # top's first sample is unreliable


def snapshot():
    vm = parse_vm_stat(output_of("vm_stat"))
    return {"timestamp": now(), **vm, "loadavg": list(os.getloadavg()),
            "thermal_pressure_level": int(output_of("notifyutil", "-g", "com.apple.system.thermalpressurelevel").split()[-1]),
            "ac_power": "'AC Power'" in output_of("pmset", "-g", "batt"),
            "low_power_mode": bool(re.search(r"lowpowermode\s+1", output_of("pmset", "-g")))}


def problems(state, limits):
    checks = ((not state["ac_power"], "not on mains power"), (state["low_power_mode"], "Low Power Mode is on"),
              (state["thermal_pressure_level"] > limits["max_thermal_pressure_level"], "thermal pressure"),
              (state["cpu_busy_fraction"] > limits["max_cpu_busy_fraction"],
               f"CPU {state['cpu_busy_fraction']:.1%} busy, limit {limits['max_cpu_busy_fraction']:.0%}"),
              (state["available_gib"] < limits["min_available_gib"],
               f"{state['available_gib']:.1f} GiB available, need {limits['min_available_gib']}"),
              (state["swap_pages"] > limits["max_swap_pages"], f"{state['swap_pages']} pages swapped during the sample"))
    return [message for failed, message in checks if failed]


def readiness(limits, attempts):
    history = []
    for attempt in range(1, attempts + 1):
        before = parse_vm_stat(output_of("vm_stat"))
        idle = parse_idle(output_of("top", "-l", "2", "-n", "0", "-s", str(limits["sample_seconds"])))
        state = snapshot()
        state.update(cpu_busy_fraction=1 - idle,
                     swap_pages=sum(state[k] - before[k] for k in ("swapins", "swapouts")))
        state["problems"] = problems(state, limits)
        history.append(state)
        print(f"Readiness {attempt}/{attempts}: {'; '.join(state['problems']) or 'ready'} "
              f"(CPU busy {1 - idle:.1%}, available {state['available_gib']:.1f} GiB, swapped {state['swap_pages']} pages, "
              f"thermal level {state['thermal_pressure_level']})", flush=True)
        if not state["problems"]:
            break
    return history


def host():
    names = ("hw.model", "machdep.cpu.brand_string", "hw.perflevel0.physicalcpu", "hw.perflevel1.physicalcpu", "hw.memsize")
    return {"platform": platform.platform(), "build": output_of("sw_vers", "-buildVersion").strip(),
            **{n: output_of("sysctl", "-n", n).strip() for n in names}}


# --- timed campaign ---------------------------------------------------------

def run(root, stage_id, approved, execute):
    if not execute or approved != sha256(PROTOCOL):
        raise ValueError("timing blocked: needs --execute and the Mac protocol's current SHA-256")
    protocol = load_protocol()
    stage = stage_spec(protocol, stage_id)
    suite = suite_of(stage)
    runs = root / "runs"
    output = runs / f"{stage_id}-run-01"
    if output.exists():
        raise FileExistsError(f"preserve and inspect the existing campaign: {output}")
    serialization_campaign.verify_prerequisite(runs, stage["requires"])
    app, digest = stage_app(root)
    environments = load_environments(root, suite)
    jobs, desktop_count = plan(protocol, stage)
    cells = stage_cells(jobs)
    ids = {scale: identity(root, suite, digest, verified_fixture(root, suite, scale)) for scale in ("tiny", stage["scale"])}
    for scale, expected in ids.items():
        verify_check(root, stage, scale, expected, cells)
    requests = {}
    history = readiness(protocol["readiness"], protocol["readiness"]["attempts"])
    if history[-1]["problems"]:
        raise SystemExit("Machine not ready; nothing was timed.")
    output.mkdir(parents=True)
    write(output / "manifest.json", {"schema_version": 1, "cohort_id": protocol["cohort_id"], "stage": stage_id,
                                     "started_utc": now(), "host": host(), "protocol": protocol,
                                     **ids[stage["scale"]], "harness_sha256": sha256(__file__),
                                     "environments": read(root / suite / "environments.json"), "readiness": history,
                                     "desktop_observations": desktop_count, "schedule": jobs})
    statuses, stopped = Counter(), None
    awake = subprocess.Popen(["/usr/bin/caffeinate", "-ims", "-w", str(os.getpid())])
    try:
        with (output / "runs.jsonl").open("x") as log:
            for number, job in enumerate(jobs, 1):
                key = (job["environment"], job["case_id"], job.get("runtime_condition"))
                if key not in requests:
                    requests[key] = make_request(protocol, stage, environments[job["environment"]],
                                                 ids[stage["scale"]]["fixture_manifest_sha256"], "measure", [job["case_id"]], job)
                request, timeout = requests[key]
                row = {**job, "started_utc": now(), "host_before": snapshot()}
                worker = launch(root, app, suite, job["environment"], fixture_path(root, suite, stage["scale"]),
                                output / "workers.noindex" / f"{number:05d}", request, timeout)  # not for Spotlight mid-run
                row.update(worker=worker, host_after=snapshot(), status=outcome(suite, job, worker))
                statuses[row["status"]] += 1
                log.write(json.dumps(row, allow_nan=False) + "\n")
                log.flush()
                os.fsync(log.fileno())
                print(f"{number}/{len(jobs)} {job['environment_label']} {job['case_id']} {row['status']}", flush=True)
                if row["status"] in ("infrastructure_failure", "cache_state_unverified"):
                    stopped = row["status"]
                elif not row["host_after"]["ac_power"]:
                    stopped = "mains power lost"
                if stopped:
                    break
    finally:
        awake.terminate()
    write(output / "summary.json", {"completed_utc": now(), "planned": len(jobs), "observed": sum(statuses.values()),
                                    "statuses": dict(statuses), "stopped": stopped,
                                    "runs_sha256": sha256(output / "runs.jsonl")})
    if statuses != {"valid": len(jobs)}:
        raise SystemExit(f"campaign incomplete or invalid: {dict(statuses)}; {stopped or ''}")
    return output


def quality(rows, flags):
    """Is this machine steady enough? Same-version ratios, spread, drift and disturbances."""
    cells = defaultdict(dict)
    metrics = []
    for row in rows:
        seen = observation(row)
        if seen:
            cells[row["environment_label"], row["case_id"]][row["block"]] = seen[0]
            metrics.append(row["worker"]["results"][0]["metrics"])
    spread = [statistics.stdev(b.values()) / statistics.mean(b.values()) for b in cells.values() if len(b) > 1]
    last = max((r["block"] for r in rows), default=0)
    drift = [math.log(b[last] / b[1]) for b in cells.values() if last > 1 and 1 in b and last in b]
    levels = [max(r["host_before"]["thermal_pressure_level"], r["host_after"]["thermal_pressure_level"]) for r in rows]
    return {"valid": len(metrics), "median_cv": statistics.median(spread) if spread else None,
            "last_block_over_first": math.exp(statistics.mean(drift)) if drift else None,
            "runs_with_thermal_pressure": sum(level > 0 for level in levels),
            "runs_with_swapping": sum(r["host_after"][k] > r["host_before"][k] for r in rows for k in ("swapouts",)),
            "runs_mostly_off_fast_cores": sum((m["p_core_cycle_fraction"] or 0) < flags["min_p_core_cycle_fraction"] for m in metrics),
            "runs_descheduled": sum(m["cpu_core_equivalents"] < flags["min_cpu_core_equivalents"] for m in metrics),
            "largest_peak_rss_gib": max((m["process_peak_rss_bytes_lifetime_through_phase"] for m in metrics), default=0) / 2**30}


def report(path):
    path = Path(path)
    manifest, summary = read(path / "manifest.json"), read(path / "summary.json")
    if sha256(path / "runs.jsonl") != summary["runs_sha256"]:
        raise ValueError("raw observations changed since the campaign finished")
    with (path / "runs.jsonl").open() as log:
        rows = [json.loads(line) for line in log]
    is_json = suite_of(stage_spec(manifest["protocol"], manifest["stage"])) == "serialization"
    detail = serialization_campaign.summarize(path) if is_json else summary_from_path(path)
    return {"cohort": manifest["cohort_id"], "stage": manifest["stage"], "statuses": summary["statuses"],
            "stability": quality(rows, manifest["protocol"]["diagnostic_flags"]), **detail}


# --- command line -----------------------------------------------------------

def main():
    global PROTOCOL
    first = argparse.ArgumentParser(add_help=False)
    first.add_argument("--protocol", type=Path, default=PROTOCOL, help="Mac protocol file; its stages are the choices")
    known, rest = first.parse_known_args()
    PROTOCOL = known.protocol
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, parents=[first])
    parser.add_argument("--root", type=Path, default=ROOT)
    commands = parser.add_subparsers(dest="command", required=True)
    stages = [s["id"] for s in read(PROTOCOL)["stages"]]
    commands.add_parser("lock", help="choose Apple silicon wheels from saved PyPI metadata; offline")
    commands.add_parser("acquire", help="download and verify the locked wheels")
    commands.add_parser("prepare", help="build and verify one offline environment per release")
    commands.add_parser("profiles", help="compare Mac wheel APIs with the desktop adapters")
    p = commands.add_parser("fixture", help="generate inputs and compare them with the desktop's")
    p.add_argument("suite", choices=LOCKS)
    p.add_argument("scale", choices=("tiny", "1m", "standard"))
    p = commands.add_parser("check", help="untimed correctness checks for one stage")
    p.add_argument("stage", choices=stages)
    p.add_argument("scale", choices=("tiny", "1m", "standard"))
    commands.add_parser("smoke", help="test the timed path on tiny inputs and discard the timings")
    commands.add_parser("doctor", help="read-only readiness check")
    commands.add_parser("plan", help="size of every stage; runs nothing")
    p = commands.add_parser("run", help="run an approved timing campaign")
    p.add_argument("stage", choices=stages)
    p.add_argument("--execute", action="store_true")
    p.add_argument("--approve-protocol-sha256", required=True)
    p = commands.add_parser("report", help="summarize a finished campaign")
    p.add_argument("run_directory", type=Path)
    args = parser.parse_args(rest)
    root, protocol = args.root, load_protocol()
    if args.command == "report":
        print(json.dumps(report(args.run_directory), indent=2, allow_nan=False))
        return
    if args.command == "plan":
        for stage in protocol["stages"]:
            jobs, desktop = plan(protocol, stage)
            print(f"{stage['id']:32}{len(jobs):6} of {desktop:5} desktop observations, "
                  f"{sum(j['is_duplicate_anchor'] for j in jobs)} same-version repeats")
        print("protocol SHA-256", sha256(PROTOCOL))
        return
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise SystemExit("this cohort runs on Apple silicon macOS only")
    ok = True
    if args.command == "lock":
        for suite, desktop in DESKTOP_LOCKS.items():
            lock = build(desktop, root / "metadata", protocol["macos_wheel_tag"])
            write(LOCKS[suite], lock)
            print(f"{suite}: {len(lock['environments'])} available, unavailable {[e['id'] for e in lock['unavailable']]}")
    elif args.command == "acquire":
        for suite in LOCKS:
            acquire(LOCKS[suite], root / suite, 6, mac_rank(protocol["macos_wheel_tag"]), MARKERS)
    elif args.command == "prepare":
        prepare(root)
    elif args.command == "profiles":
        check_profiles(root)
    elif args.command == "fixture":
        different = make_fixture(root, args.suite, args.scale)
        print(f"{args.suite} {args.scale}: {'identical to the desktop' if not different else f'DIFFERENT {different}'}")
        ok = not different
    elif args.command == "check":
        ok = check(root, args.stage, args.scale)
    elif args.command == "smoke":
        ok = smoke(root)
    elif args.command == "doctor":
        print(json.dumps(host(), indent=2))
        ok = not readiness(protocol["readiness"], 1)[-1]["problems"]
    else:
        print(run(root, args.stage, args.approve_protocol_sha256, args.execute))
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
