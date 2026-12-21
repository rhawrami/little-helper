#!/usr/bin/env python3
"""Inspect existing phase-scoped reads/faults; no workloads or system changes."""
import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path
import statistics as st

def analyze(run):
    raw=(run/"runs.jsonl").read_bytes()
    summary=json.loads((run/"summary.json").read_text())
    if hashlib.sha256(raw).hexdigest()!=summary["runs_sha256"]:raise ValueError("raw digest mismatch")
    rows=[json.loads(line) for line in raw.splitlines() if line.strip()]
    if len(rows)!=summary["observed"] or summary["statuses"]!={"valid":len(rows)}:raise ValueError("invalid or incomplete run")
    groups=defaultdict(list)
    for r in rows:
        x=r["worker"]["results"][0];m=x["metrics"]
        if r["status"]!="valid" or x["status"]!="valid" or not x["cache_state_before"]["verified"]:raise ValueError("invalid observation")
        for key in [("workload",r["package"],r["case_id"]),("block",r["block"]),("total",)]:
            groups[key].append(m)
    out=[]
    for key,ms in groups.items():
        read=[m["process_io_delta"]["read_bytes"] for m in ms]
        cpu=[(m["cpu_user_ns"]+m["cpu_system_ns"])/1e6 for m in ms]
        wall=[m["wall_ns"]/1e6 for m in ms]
        out.append({"group":key,"observations":len(ms),
                    "cgroup_read_runs":sum(m["cgroup_io_read_bytes"]>0 for m in ms),
                    "process_read_runs":sum(v>0 for v in read),
                    "major_fault_runs":sum(m["major_faults"]>0 for m in ms),
                    "process_read_mib_median":st.median(read)/2**20,
                    "process_read_mib_p90":st.quantiles(read,n=10,method="inclusive")[8]/2**20,
                    "major_fault_median":st.median(m["major_faults"] for m in ms),
                    "wall_ms_median":st.median(wall),"cpu_ms_median":st.median(cpu),
                    "wall_minus_cpu_ms_median":st.median(a-b for a,b in zip(wall,cpu))})
    return {"raw_sha256":summary["runs_sha256"],"groups":sorted(out,key=lambda x:tuple(map(str,x["group"]))),
            "scope":"Phase deltas, including all A and B trials; cgroup device reads are not summed for volume because stacked devices may double-account. Resident group-by has no intended dataset reads during timing. I/O provenance cannot be identified by these counters alone."}

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("run",type=Path);args=p.parse_args()
    result=analyze(args.run);out=args.run/"analysis/runtime-io-diagnostics.json";out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")
    print(out)
