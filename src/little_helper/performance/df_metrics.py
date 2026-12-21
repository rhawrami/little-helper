"""Phase-scoped process and cgroup measurements (Linux, cgroups v2).

No privileges or sysctls changed. Unsupported PMU metrics explicitly null.
"""
from __future__ import annotations

import os
import re
from collections import defaultdict
import resource
import time
from pathlib import Path


def read_text(path):
    try:return Path(path).read_text().strip()
    except OSError:return None


def kv(path):
    text=read_text(path)
    if text is None:return None
    result={}
    for line in text.splitlines():
        fields=line.replace(":"," ",1).split()
        if len(fields)>=2:
            try:result[fields[0]]=int(fields[1])
            except ValueError:continue
    return result


def value(path):
    x=read_text(path)
    if x is None:return None
    try:return int(x)
    except ValueError:return x


def parse_cpus(text):
    if not text:return set()
    result=set()
    for part in text.split(","):
        if "-" in part:
            a,b=map(int,part.split("-"));result.update(range(a,b+1))
        else:result.add(int(part))
    return result


def find_cgroup():
    # cgroupns=private exposes the container's cgroup as /sys/fs/cgroup.
    # If kernel mounts hierarchy instead, use its own /proc/self/cgroup path.
    entry=next((x[3:] for x in (read_text("/proc/self/cgroup") or "").splitlines() if x.startswith("0::")),None)
    if entry is None: return None
    base=Path("/sys/fs/cgroup")
    rel=Path(entry.lstrip("/"))
    if ".." in rel.parts:return None
    child=base/rel
    if (child/"memory.max").exists():return child
    return None


def verify_thread_affinity(cpus):
    """Check every currently live thread; narrower subsets are permitted."""
    allowed=set(cpus)
    observed={}
    for path in Path("/proc/self/task").iterdir():
        tid=int(path.name)
        try:mask=sorted(os.sched_getaffinity(tid))
        except ProcessLookupError:continue  # a thread exited during enumeration
        if not mask or not set(mask)<=allowed:
            raise RuntimeError(f"thread {tid} affinity {mask} outside {sorted(allowed)}")
        observed[str(tid)]=mask
    if not observed:raise RuntimeError("no live thread affinity observed")
    return observed


def verify_limits(cpus,memory,swap,pids,cpu_binding):
    cg=find_cgroup()
    if cg is None:raise RuntimeError("cannot locate private cgroup v2")
    actual={"cgroup_path":str(cg),"memory_max":value(cg/"memory.max"),"swap_max":value(cg/"memory.swap.max"),
            "pids_max":value(cg/"pids.max"),"cpuset_effective":read_text(cg/"cpuset.cpus.effective"),
            "cpu_max":read_text(cg/"cpu.max"),"affinity":sorted(os.sched_getaffinity(0)),
            "cpu_binding":cpu_binding,"thread_affinity":verify_thread_affinity(cpus)}
    if (actual["memory_max"]!=memory or actual["swap_max"]!=swap or actual["pids_max"]!=pids
        or actual["affinity"]!=sorted(cpus)):
        raise RuntimeError(f"cgroup/affinity limits mismatch: {actual}")
    if cpu_binding=="cgroup-cpuset":
        if parse_cpus(actual["cpuset_effective"])!=set(cpus):
            raise RuntimeError(f"cpuset mismatch: {actual}")
    elif cpu_binding=="process-affinity":
        # The ancestor cpuset may constrain us but need not be delegated.
        if actual["cpuset_effective"] and not set(cpus)<=parse_cpus(actual["cpuset_effective"]):
            raise RuntimeError(f"requested CPUs outside effective cpuset: {actual}")
    else:raise ValueError("unknown CPU binding policy")
    if not actual["cpu_max"] or actual["cpu_max"].split()[0]!="max":
        raise RuntimeError(f"unexpected CPU quota: {actual['cpu_max']}")
    return actual


def io_stats(cg):
    text=read_text(cg/"io.stat")
    if text is None:return None
    result={}
    for line in text.splitlines():
        parts=line.split()
        if not parts:continue
        result[parts[0]]={k:int(v) for k,v in (p.split("=",1) for p in parts[1:])}
    return result


def cg_snapshot(cg):
    if cg is None:return None
    return {"memory_current_bytes":value(cg/"memory.current"),"memory_peak_bytes":value(cg/"memory.peak"),
            "memory_stat":kv(cg/"memory.stat"),"memory_events":kv(cg/"memory.events"),
            "cpu_stat":kv(cg/"cpu.stat"),"io_stat":io_stats(cg),
            "pressure":{k:read_text(cg/(k+".pressure")) for k in ("cpu","memory","io")}}


def usage():
    r=resource.getrusage(resource.RUSAGE_SELF)
    return {"cpu_user_ns":round(r.ru_utime*1e9),"cpu_system_ns":round(r.ru_stime*1e9),
            "minor_faults":r.ru_minflt,"major_faults":r.ru_majflt,
            "voluntary_context_switches":r.ru_nvcsw,"involuntary_context_switches":r.ru_nivcsw,
            "rss_peak_bytes":r.ru_maxrss*1024}


def rss():
    status=read_text("/proc/self/status") or ""
    row=next((l for l in status.splitlines() if l.startswith("VmRSS:")),None)
    return int(row.split()[1])*1024 if row else None


def diff(before,after,keys=None):
    if before is None or after is None:return None
    return {k:after[k]-before[k] for k in (keys or before.keys()&after.keys()) if k in before and k in after}


def io_diff(before,after):
    if before is None or after is None:return None
    result={}
    for dev,stats in after.items():
        result[dev]={key:val-before.get(dev,{}).get(key,0) for key,val in stats.items()}
    return result


def proc_status_bytes(field):
    text=read_text("/proc/self/status") or ""
    row=next((l for l in text.splitlines() if l.startswith(field+":")),None)
    return int(row.split()[1])*1024 if row else None


def reset_phase_hwm():
    """Reset only this worker's RSS high-water mark (Linux clear_refs value 5).
    Optional: read-only proc or unsupported kernel produces explicit unavailable.
    """
    prior=proc_status_bytes("VmHWM")
    if prior is None:
        return {"reset":False,"prior_peak_bytes":None,"error":"VmHWM unavailable"}
    try:
        Path("/proc/self/clear_refs").write_text("5\n")
    except OSError as exc:
        return {"reset":False,"prior_peak_bytes":prior,"error":str(exc)}
    return {"reset":True,"prior_peak_bytes":prior,"error":None}


def mapping_class(path):
    if path.startswith("/fixture/"):return "dataset"
    if path.startswith("/scratch/"):return "scratch"
    if path.startswith("/opt/bench-env/"):return "target_environment"
    if path.startswith(("/usr/","/lib/","/lib64/","/app/")):return "system_runtime"
    if not path or path.startswith("["):return "anonymous_or_special"
    return "other_file"


def parse_smaps(text):
    """Per-path mapping RSS/anonymous/size snapshots; not fault or I/O attribution."""
    totals=defaultdict(lambda:{"size_bytes":0,"rss_bytes":0,"anonymous_bytes":0})
    current=None
    header=re.compile(r"^[0-9a-f]+-[0-9a-f]+\s+\S+\s+\S+\s+\S+\s+\d+(?:\s+(.*))?$")
    fields={"Size":"size_bytes","Rss":"rss_bytes","Anonymous":"anonymous_bytes"}
    for line in text.splitlines():
        match=header.match(line)
        if match:
            current=match.group(1) or "[anonymous]"
            totals[current]  # include mapped paths with zero RSS
        elif current is not None and ":" in line:
            key,rest=line.split(":",1)
            if key in fields:totals[current][fields[key]]+=int(rest.split()[0])*1024
    return {k:dict(v) for k,v in totals.items()}


def mapping_snapshot():
    text=read_text("/proc/self/smaps")
    if not text:return {"available":False,"reason":"smaps unavailable"}
    files=parse_smaps(text)
    classes=defaultdict(lambda:{"size_bytes":0,"rss_bytes":0,"anonymous_bytes":0})
    for path,metrics in files.items():
        for key,val in metrics.items():classes[mapping_class(path)][key]+=val
    return {"available":bool(files),"classes":dict(classes),"paths":files}


def mapping_delta(before,after):
    if not before.get("available") or not after.get("available"):return {"available":False}
    def changes(key):
        a,b=before[key],after[key]
        return {path:{k:b.get(path,{}).get(k,0)-a.get(path,{}).get(k,0)
                      for k in ("size_bytes","rss_bytes","anonymous_bytes")}
                for path in sorted(a.keys()|b.keys())}
    return {"available":True,"classes":changes("classes"),"paths":changes("paths"),
            "scope":"change in mapped resident memory; not a count of page faults or storage reads"}


def measure(call,threads,phase_hwm=False):
    """Timing boundary wraps exactly the materializing call; validation is later.

    rusage deltas bracket timer calls, cgroup deltas also include small sampling
    overhead. Peak RSS/cgroup peak are lifetime through phase-end, not phase-only.
    """
    cg=find_cgroup()
    base_rss=rss();before_io=kv("/proc/self/io");before_cg=cg_snapshot(cg)
    hwm=reset_phase_hwm() if phase_hwm else None
    before=usage();start=time.perf_counter_ns()
    result=call()
    elapsed=time.perf_counter_ns()-start;after=usage()
    phase_peak=proc_status_bytes("VmHWM") if hwm and hwm["reset"] else None
    after_cg=cg_snapshot(cg);after_io=kv("/proc/self/io")
    delta=diff(before,after,[k for k in before if k!="rss_peak_bytes"])
    cpu=delta["cpu_user_ns"]+delta["cpu_system_ns"]
    metrics={"wall_ns":elapsed,**delta,
             "cpu_core_equivalents":cpu/elapsed if elapsed else None,
             "cpu_utilization_fraction_of_assigned_cores":cpu/elapsed/threads if elapsed else None,
             "rss_baseline_bytes":base_rss,"process_peak_rss_bytes_lifetime_through_phase":after["rss_peak_bytes"],
             "phase_rss_peak_sampled_bytes":None,
             "process_io_delta":diff(before_io,after_io),"cgroup_before":before_cg,"cgroup_after":after_cg,
             "cgroup_cpu_delta":diff(before_cg["cpu_stat"],after_cg["cpu_stat"]) if before_cg and after_cg else None,
             "cgroup_io_delta":io_diff(before_cg["io_stat"],after_cg["io_stat"]) if before_cg and after_cg else None,
             "cgroup_memory_events_delta":diff(before_cg["memory_events"],after_cg["memory_events"]) if before_cg and after_cg else None,
             "resource_scope":{"rusage":"process all threads, delta bracketing timed operation",
                               "cgroup":"snapshot deltas include measurement overhead; memory peak lifetime through phase-end",
                               "rss_sampling":"not implemented; lifetime peak is not phase peak",
                               "pmu":"not collected; perf unavailable in managed session; separate counter pass required"},
             "cycles":None,"instructions":None,"task_clock_ns":None,"branch_misses":None,"cache_misses":None,
             "perf_time_enabled_ns":None,"perf_time_running_ns":None}
    if hwm is not None:
        metrics["phase_rss_peak_kernel_hwm_bytes"]=phase_peak
        metrics["phase_rss_baseline_bytes"]=base_rss
        metrics["phase_rss_hwm_reset"]=hwm
        if phase_peak is not None:
            metrics["process_peak_rss_bytes_lifetime_through_phase"]=max(hwm["prior_peak_bytes"],phase_peak,after["rss_peak_bytes"])
            metrics["resource_scope"]["rss_sampling"]="kernel VmHWM reset just before phase; phase peak includes baseline, approximate boundary; lifetime reconstructed from pre-reset and post-phase maxima"
        else:
            metrics["resource_scope"]["rss_sampling"]="kernel phase HWM unavailable; lifetime only"
    if after_cg:
        metrics["cgroup_memory_peak_bytes"]=after_cg["memory_peak_bytes"]
        stat=after_cg["memory_stat"] or {}
        metrics["cgroup_anon_bytes"]=stat.get("anon")
        metrics["cgroup_file_bytes"]=stat.get("file")
    if metrics["cgroup_cpu_delta"] is not None:
        metrics["cgroup_cpu_usec"]=metrics["cgroup_cpu_delta"].get("usage_usec")
        metrics["cgroup_throttled_usec"]=metrics["cgroup_cpu_delta"].get("throttled_usec")
    if metrics["cgroup_memory_events_delta"] is not None:
        metrics["cgroup_oom_events"]=metrics["cgroup_memory_events_delta"].get("oom_kill")
    if metrics["cgroup_io_delta"] is not None:
        metrics["cgroup_io_read_bytes"]=sum(d.get("rbytes",0) for d in metrics["cgroup_io_delta"].values())
        metrics["cgroup_io_write_bytes"]=sum(d.get("wbytes",0) for d in metrics["cgroup_io_delta"].values())
    return result,metrics
