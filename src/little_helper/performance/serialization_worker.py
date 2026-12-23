"""Container entry point: untimed contract checks, or one explicitly authorized timed call."""
from __future__ import annotations

import gc
import hashlib
import json
import math
import os
import platform
import sys
import traceback
from pathlib import Path

from .df_metrics import measure, verify_limits, verify_thread_affinity
from .serialization_cases import prepare_case, strict_loads
from .serialization_validate import installed_version, validate

APP, FIXTURE, SCRATCH = Path("/app"), Path("/fixture"), Path("/scratch")


def semantic_digest(output):
    """Hash of the values in an output, whatever spelling the library chose for them."""
    if type(output) is bytes:
        output = [strict_loads(line) for line in output.splitlines()]
    elif type(output[0]) is bytes:
        output = [strict_loads(document) for document in output]
    return hashlib.sha256(json.dumps(output, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def iterations_for(condition, phase_bytes, payload_bytes):
    if condition == "first-use":
        return 1
    if condition == "hot-runtime":
        return math.ceil(phase_bytes / payload_bytes)
    raise ValueError(f"unknown runtime condition {condition}")


def timed_case(request, protocol, fixture=FIXTURE):
    case = next(c for c in protocol["cases"] if c["id"] == request["case_id"])
    condition = request["runtime_condition"]
    call, verify, meta = prepare_case(request["project"], case, fixture)
    iterations = iterations_for(condition, protocol["design"]["hot_phase_bytes"], meta["bytes"])
    if condition == "hot-runtime":
        call()
    # Large prepared inputs would otherwise be rescanned by collections during the phase.
    gc.collect()
    gc.freeze()
    verify_thread_affinity(request["cpus"])

    def repeated():
        for _ in range(iterations - 1):
            call()  # its result is freed here, inside the phase
        return call()

    output, metrics = measure(call if iterations == 1 else repeated, request["threads"], phase_hwm=True)
    verify_thread_affinity(request["cpus"])
    checked = verify(output)
    return {"case_id": case["id"], "runtime_condition": condition, "status": "valid", "iterations": iterations,
            "input_dataset_sha256": meta["sha256"], "payload_bytes": meta["bytes"], "documents": meta["documents"],
            "canonical_output_sha256": semantic_digest(output), "metrics": metrics, **checked}


def main(request):
    mode = request["mode"]
    if mode not in ("validate", "measure"):
        raise ValueError("invalid worker mode")
    if mode == "measure" and os.environ.get("LH_BENCH_AUTHORIZE_TIMING") != "1":
        raise RuntimeError("timing not authorized")
    os.sched_setaffinity(0, request["cpus"])  # before any target library is imported
    limits = verify_limits(request["cpus"], request["memory_cap_bytes"], request["swap_cap_bytes"],
                           request["pids_limit"], request["cpu_binding"])
    if not os.statvfs(FIXTURE).f_flag & os.ST_RDONLY:
        raise RuntimeError("fixture mount is not read-only")
    if hashlib.sha256((FIXTURE / "manifest.json").read_bytes()).hexdigest() != request["fixture_manifest_sha256"]:
        raise ValueError("fixture manifest mismatch")
    if mode == "validate":
        return {**validate(APP / "protocol.json", FIXTURE, request["project"], request["version"],
                           collect_errors=True), "affinity": limits}
    if installed_version(request["project"]) != request["version"]:
        raise ValueError("installed version differs from request")
    try:
        result = timed_case(request, json.loads((APP / "protocol.json").read_text()))
    except Exception as exc:
        result = {"case_id": request["case_id"], "runtime_condition": request["runtime_condition"],
                  "status": "worker_failure", "error": f"{type(exc).__name__}: {exc}",
                  "traceback": traceback.format_exc()[-8000:]}
    return {"schema_version": 1, "mode": mode, "project": request["project"], "version": request["version"],
            "python": platform.python_version(), "affinity": limits, "results": [result]}


if __name__ == "__main__":
    try:
        response = main(json.load(sys.stdin))
    except Exception as exc:
        response = {"status": "infrastructure_failure", "error": f"{type(exc).__name__}: {exc}",
                    "traceback": traceback.format_exc()[-8000:]}
    with (SCRATCH / "result.json").open("x") as handle:
        json.dump(response, handle, indent=2, allow_nan=False)
