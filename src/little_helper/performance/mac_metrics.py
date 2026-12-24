"""macOS counterpart of df_metrics.measure: same timing boundary, native counters.

The wall clock wraps exactly the materializing call, as on the desktop. Everything
macOS cannot provide (CPU pinning, cgroups, per-phase peak memory) is an explicit null.
"""
from __future__ import annotations

import ctypes
import os
import resource
import time

QOS_USER_INTERACTIVE = 0x21
RUSAGE_INFO_V6 = 6
# Positions of uint64 fields after the 16-byte UUID in rusage_info_v6, <sys/resource.h>.
FIELDS = {"resident_bytes": 6, "disk_read_bytes": 16, "disk_write_bytes": 17, "instructions": 29, "cycles": 30,
          "p_core_instructions": 38, "p_core_cycles": 39}


class RusageInfo(ctypes.Structure):
    # Larger than V6 needs, so a later kernel that appends fields cannot overrun it.
    _fields_ = [("uuid", ctypes.c_uint8 * 16), ("values", ctypes.c_uint64 * 80)]


def system_library():
    return ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)


def request_fast_cores():
    """Ask for the highest quality of service on this thread. A preference, not pinning."""
    return system_library().pthread_set_qos_class_self_np(QOS_USER_INTERACTIVE, 0) == 0


def kernel_counters():
    info = RusageInfo()
    if system_library().proc_pid_rusage(os.getpid(), RUSAGE_INFO_V6, ctypes.byref(info)) != 0:
        raise OSError(ctypes.get_errno(), "proc_pid_rusage failed")
    return {name: info.values[index] for name, index in FIELDS.items()}


def usage():
    r = resource.getrusage(resource.RUSAGE_SELF)
    return {"cpu_user_ns": round(r.ru_utime * 1e9), "cpu_system_ns": round(r.ru_stime * 1e9),
            "minor_faults": r.ru_minflt, "major_faults": r.ru_majflt,
            "voluntary_context_switches": r.ru_nvcsw, "involuntary_context_switches": r.ru_nivcsw,
            "rss_peak_bytes": r.ru_maxrss}  # bytes on macOS, kilobytes on Linux


def measure(call, threads, phase_hwm=False):
    counters = kernel_counters()
    before = usage()
    start = time.perf_counter_ns()
    result = call()
    elapsed = time.perf_counter_ns() - start
    after = usage()
    counters_after = kernel_counters()
    delta = {k: after[k] - before[k] for k in before if k != "rss_peak_bytes"}
    kernel = {k: counters_after[k] - counters[k] for k in counters if k != "resident_bytes"}
    cpu = delta["cpu_user_ns"] + delta["cpu_system_ns"]
    return result, {
        "wall_ns": elapsed, **delta, **kernel,
        "cpu_core_equivalents": cpu / elapsed if elapsed else None,
        "cpu_utilization_fraction_of_assigned_cores": cpu / elapsed / threads if elapsed else None,
        "p_core_cycle_fraction": kernel["p_core_cycles"] / kernel["cycles"] if kernel["cycles"] else None,
        "rss_baseline_bytes": counters["resident_bytes"],
        "process_peak_rss_bytes_lifetime_through_phase": after["rss_peak_bytes"],
        "phase_rss_peak_kernel_hwm_bytes": None,
        "resource_scope": {"rusage": "process all threads, delta bracketing timed operation",
                           "kernel_counters": "proc_pid_rusage deltas; include small sampling overhead",
                           "rss": "whole-process lifetime peak; macOS has no per-phase reset",
                           "cpu": "no pinning on macOS; p_core_cycle_fraction shows where work ran"}}
