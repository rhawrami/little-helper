"""Dataframe worker: validation is untimed; timing requires explicit gated mode."""
from __future__ import annotations

import gc
import hashlib
import importlib.metadata
import json
import os
import sys
import traceback
from pathlib import Path

if __package__:
    from .df_adapters import adapter
    from .df_contract import CASES, validate_table
    from .df_cache import input_files,prepare_cache,verify_cache_probe
    from .df_metrics import verify_limits,verify_thread_affinity,measure,usage,kv,diff,mapping_snapshot,mapping_delta
else:
    from df_adapters import adapter
    from df_contract import CASES,validate_table
    from df_cache import input_files,prepare_cache,verify_cache_probe
    from df_metrics import verify_limits,verify_thread_affinity,measure,usage,kv,diff,mapping_snapshot,mapping_delta

FIXTURE=Path("/fixture")
SCRATCH=Path("/scratch")


def input_digest(manifest,case):
    return hashlib.sha256(json.dumps({f:manifest["files"][f] for f in input_files(manifest,case)},
                                     sort_keys=True,separators=(",",":")).encode()).hexdigest()


def write_result(output,data):
    with output.open("x") as f:json.dump(data,f,indent=2,allow_nan=False);f.write("\n")


def installed(pins):
    result={}
    for k,v in pins.items():
        actual=importlib.metadata.version(k)
        if actual!=v:raise ValueError(f"installed {k} {actual}, expected {v}")
        result[k]=actual
    return result


def cache_probe(scratch):
    name="cache-probe.bin"
    p=scratch/name
    with p.open("xb") as f:
        f.write(b"\x17"*(2<<20));f.flush();os.fsync(f.fileno())
    try:return verify_cache_probe(scratch,name)
    finally:p.unlink()


def check_case(req,case,manifest,measured=False,runtime_condition=None):
    # No worker-side wall-clock timing in correctness mode; new protocols also verify cache/conditioning.
    project,version=req["project"],req["version"]
    scratch=SCRATCH/("case-"+case+("-"+runtime_condition if runtime_condition else ""));scratch.mkdir(exist_ok=False)
    files=input_files(manifest,case)
    item={"case_id":case,"input_dataset_sha256":input_digest(manifest,case),
          "input_rows":manifest["rows"],"input_dimension_rows":manifest["dimensions"] if "customers.csv" in files else 0,
          "input_files":files,"input_file_bytes":sum(manifest["files"][f]["bytes"] for f in files)}
    if runtime_condition is not None:item["runtime_condition"]=runtime_condition
    instance=None
    try:
        instance=adapter(project,version,FIXTURE,req["threads"],scratch)
        instance.prepare(case)
        if runtime_condition == "hot-runtime":
            # Same operation, same prepared instance/connection; operations are
            # read-only on resident inputs. Release output before repeating.
            # Full digest is checked in validation (not immediately before a
            # timed phase, where hashing would warm unrelated code/allocators).
            if req["case_caches"][case]!="resident-input":
                warm_cache=prepare_cache(FIXTURE,files,"warm-file",req["warm_file_min"],req["cold_file_max"])
                if not warm_cache["verified"]:
                    return {**item,"status":"cache_state_unverified","warmup_cache_state":warm_cache}
                item["warmup_cache_state"]=warm_cache
            before=usage();before_io=kv("/proc/self/io")
            warm=instance.run(case)
            after=usage();after_io=kv("/proc/self/io")
            warm_info={"output_rows":warm.num_rows,"process_io_delta":diff(before_io,after_io),
                       "rusage_delta":diff(before,after,[k for k in before if k!="rss_peak_bytes"])}
            if not measured:
                warm_info["correctness"]=validate_table(warm,case)
                if warm_info["correctness"]!=manifest["reference"][case]:
                    return {**item,"status":"incorrect_warmup_output","runtime_warmup":warm_info}
            elif warm.num_rows!=manifest["reference"][case]["rows"]:
                return {**item,"status":"incorrect_warmup_output","runtime_warmup":warm_info}
            del warm
            gc.collect()
            item["runtime_warmup"]=warm_info
        item["thread_affinity_before"]=verify_thread_affinity(req["cpus"])
        # For the new protocol, exercise actual per-case cache conditions even
        # during untimed validation. For hot runtime/cold file, evict *after*
        # warmup; if a retained mapping prevents eviction, fail closed.
        diagnose=measured and runtime_condition is not None and req.get("runtime_mapping_diagnostics",False)
        mappings_before=mapping_snapshot() if diagnose else None
        if measured or runtime_condition is not None:
            cache_state=req["case_caches"][case] if runtime_condition is not None else req["cache"]
            try:cache=prepare_cache(FIXTURE,input_files(manifest,case),cache_state,
                                    req["warm_file_min"],req["cold_file_max"])
            except (OSError,ValueError) as exc:
                return {**item,"status":"cache_state_unverified","error":str(exc)}
            item["cache_state_before"]=cache
            if not cache["verified"]:return {**item,"status":"cache_state_unverified"}
        if measured:
            if runtime_condition is None:
                table,metrics=measure(lambda:instance.run(case),req["threads"])
            else:
                table,metrics=measure(lambda:instance.run(case),req["threads"],phase_hwm=req.get("phase_hwm",False))
            if diagnose:
                mappings_after=mapping_snapshot()
                item["runtime_mapping_diagnostics"]={"before":mappings_before,"after":mappings_after,
                                                    "delta":mapping_delta(mappings_before,mappings_after)}
            item["metrics"]=metrics
            item["scratch_file_bytes_at_phase_end"]=sum(p.stat().st_size for p in scratch.rglob("*") if p.is_file())
        else:
            table=instance.run(case)
        item["thread_affinity_after"]=verify_thread_affinity(req["cpus"])
        # Only after phase end; no validation overhead in recorded metrics.
        got=validate_table(table,case)
        item.update(output_rows=got["rows"],canonical_output_sha256=got["sha256"],
                    expected=manifest["reference"][case],diagnostics=instance.diagnostics())
        item["status"]="valid" if got==manifest["reference"][case] else "incorrect_output"
        if measured:
            seconds=item["metrics"]["wall_ns"]/1e9
            item["metrics"]["rows_per_second"]=manifest["rows"]/seconds if seconds else None
            item["metrics"]["output_rows_per_second"]=got["rows"]/seconds if seconds else None
            item["metrics"]["input_file_bytes_per_second"]=item["input_file_bytes"]/seconds if seconds and cache_state!="resident-input" else None
        return item
    except NotImplementedError as exc:
        return {**item,"status":"adapter_unverified","error":str(exc)}
    except Exception as exc:
        return {**item,"status":"worker_failure","error":f"{type(exc).__name__}: {exc}",
                "traceback":traceback.format_exc()[-12000:]}
    finally:
        if instance is not None:
            instance.close()


def main(req):
    mode=req["mode"]
    if mode not in ("validate","measure"):raise ValueError("invalid worker mode")
    if mode=="measure" and os.environ.get("LH_BENCH_AUTHORIZE_TIMING")!="1":
        raise RuntimeError("timing not authorized")
    if tuple(sys.version_info[:3])!=(3,11,16):raise ValueError("wrong CPython version")
    cpus=req["cpus"]
    if not cpus or len(cpus)!=req["threads"]:raise ValueError("invalid affinity")
    # Bind our own main thread before importing target libraries. New native
    # threads inherit the mask; verify their live masks around the work.
    cpu_binding=req["cpu_binding"]
    if cpu_binding=="process-affinity":
        os.sched_setaffinity(0,set(cpus))
    elif cpu_binding!="cgroup-cpuset":raise ValueError("unknown CPU binding policy")
    limits=verify_limits(cpus,req["memory_cap_bytes"],req["swap_cap_bytes"],req["pids_limit"],cpu_binding)
    if not os.statvfs(FIXTURE).f_flag & os.ST_RDONLY:
        raise RuntimeError("fixture mount is not read-only")
    if Path("/run/secrets").is_dir() and any(Path("/run/secrets").iterdir()):
        raise RuntimeError("unexpected automatic secret mount; refusing target imports")
    pins=installed(req["pins"])
    raw=(FIXTURE/"manifest.json").read_bytes()
    if hashlib.sha256(raw).hexdigest()!=req["fixture_manifest_sha256"]:
        raise ValueError("dataset manifest mismatch")
    manifest=json.loads(raw)
    cases=req["cases"]
    if not cases or any(c not in CASES for c in cases) or (mode=="measure" and len(cases)!=1):
        raise ValueError("invalid worker cases")
    probe=None
    if mode=="validate":
        try:probe=cache_probe(SCRATCH)
        except Exception as exc:probe={"verified":False,"error":str(exc)}
    conditions=req.get("runtime_conditions")
    if conditions is not None:
        if (not isinstance(conditions,list) or not conditions or len(conditions)!=len(set(conditions))
            or any(c not in ("first-use","hot-runtime") for c in conditions)
            or (mode=="measure" and len(conditions)!=1)
            or set(req.get("case_caches",{}))!=set(cases)
            or any(v not in ("resident-input","warm-file","cold-file") for v in req["case_caches"].values())):
            raise ValueError("invalid runtime conditioning request")
        if mode=="measure" and req["cache"]!=req["case_caches"][cases[0]]:
            raise ValueError("scheduled and requested cache conditions differ")
        outcomes=[check_case(req,c,manifest,mode=="measure",condition)
                  for condition in conditions for c in cases]
    else:
        outcomes=[check_case(req,c,manifest,mode=="measure") for c in cases]
    return {"schema_version":1,"mode":mode,"project":req["project"],"version":req["version"],
            "python":sys.version,"installed_pins":pins,"affinity":limits,"cache_probe":probe,
            "results":outcomes}


if __name__=="__main__":
    try:
        request=json.load(sys.stdin)
        response=main(request)
    except Exception as exc:
        response={"schema_version":1,"status":"infrastructure_failure","error":f"{type(exc).__name__}: {exc}",
                  "traceback":traceback.format_exc()[-12000:]}
    write_result(SCRATCH/"result.json",response)
