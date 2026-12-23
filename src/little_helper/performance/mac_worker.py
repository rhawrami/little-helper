"""macOS worker: the desktop's own check_case and timed_case with macOS hooks.

The two desktop workers define what is prepared, warmed, collected, timed and
checked. They are used unmodified; only their Linux-only helpers are replaced, so
the timing boundary cannot drift from the desktop's.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import sys
import traceback
from pathlib import Path

from . import mac_metrics

PYTHON = (3, 11, 16)


def no_pinning(cpus):
    return None  # recorded in results as null: macOS has no thread affinity to verify


def dataframe(request, fixture, scratch, manifest):
    from . import df_worker as worker
    worker.FIXTURE, worker.SCRATCH = fixture, scratch
    worker.measure, worker.usage, worker.verify_thread_affinity = mac_metrics.measure, mac_metrics.usage, no_pinning
    pins = worker.installed(request["pins"])
    measured = request["mode"] == "measure"
    if measured and (len(request["cases"]) != 1 or len(request.get("runtime_conditions") or [None]) != 1):
        raise ValueError("one case and one runtime arm per timed process")
    caches = request.get("case_caches") or {c: request["cache"] for c in request["cases"]}
    if any(state == "cold-file" for state in caches.values()):
        raise ValueError("cold-file cases are excluded on macOS")
    results = [worker.check_case(request, case, manifest, measured, condition)
               for condition in request.get("runtime_conditions") or [None] for case in request["cases"]]
    return {"installed_pins": pins, "results": results}


def serialization(request, fixture, protocol_path):
    from . import serialization_worker as worker
    from .serialization_validate import installed_version, validate
    worker.measure, worker.verify_thread_affinity = mac_metrics.measure, no_pinning
    if request["mode"] == "validate":
        return validate(protocol_path, fixture, request["project"], request["version"], collect_errors=True)
    if installed_version(request["project"]) != request["version"]:
        raise ValueError("installed version differs from request")
    try:
        result = worker.timed_case(request, json.loads(protocol_path.read_text()), fixture)
    except Exception as exc:
        result = {"case_id": request["case_id"], "runtime_condition": request["runtime_condition"],
                  "status": "worker_failure", "error": f"{type(exc).__name__}: {exc}",
                  "traceback": traceback.format_exc()[-8000:]}
    return {"results": [result]}


def main(request):
    if request["mode"] not in ("validate", "measure"):
        raise ValueError("invalid worker mode")
    if request["mode"] == "measure" and os.environ.get("LH_BENCH_AUTHORIZE_TIMING") != "1":
        raise RuntimeError("timing not authorized")
    if platform.system() != "Darwin" or platform.machine() != "arm64" or sys.version_info[:3] != PYTHON:
        raise ValueError(f"needs native arm64 CPython {PYTHON}")
    fixture, scratch = Path(request["fixture"]), Path(request["scratch"])
    raw = (fixture / "manifest.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != request["fixture_manifest_sha256"]:
        raise ValueError("fixture manifest mismatch")
    # Before target libraries are imported, as the desktop does with affinity.
    fast = mac_metrics.request_fast_cores()
    if request["suite"] == "dataframe":
        body = dataframe(request, fixture, scratch, json.loads(raw))
    else:
        body = serialization(request, fixture, Path(__file__).parents[2] / "protocol.json")
    return {"schema_version": 1, "mode": request["mode"], "project": request["project"], "version": request["version"],
            "python": sys.version, "qos_user_interactive": fast, "affinity": None, **body}


def entry():
    request = json.load(sys.stdin)
    try:
        response = main(request)
    except Exception as exc:
        response = {"status": "infrastructure_failure", "error": f"{type(exc).__name__}: {exc}",
                    "traceback": traceback.format_exc()[-8000:]}
    with (Path(request["scratch"]) / "result.json").open("x") as handle:
        json.dump(response, handle, indent=2, allow_nan=False)
