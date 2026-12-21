#!/usr/bin/env python3
"""Read a completed monthly sentinel campaign; write only derived analysis files.

No workloads are executed. All A measurements are retained, even noisy ones.
Use the same six complete randomized blocks for ratio estimates and intervals.
"""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import statistics as st

PROJECTS = ("pandas", "polars", "duckdb")
CASES = ("csv-read-warm", "group-high", "sales-report-warm")
BLOCKS = set(range(1, 7))
T_CRITICAL = 2.5705818366  # two-sided 95%, df=5
MIB = 2**20


def require(condition, message):
    if not condition:
        raise ValueError(message)


def ratio(logs):
    require(len(logs) == 6, "expected six complete paired blocks")
    mean = st.mean(logs)
    half = T_CRITICAL * st.stdev(logs) / math.sqrt(len(logs))
    return {"speedup": math.exp(mean), "ci95_low": math.exp(mean-half),
            "ci95_high": math.exp(mean+half)}


def csv_write(path, rows):
    require(bool(rows), f"empty output {path}")
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def analyze(root):
    manifest = json.loads((root/"manifest.json").read_text())
    summary = json.loads((root/"summary.json").read_text())
    raw = (root/"runs.jsonl").read_bytes()
    require(hashlib.sha256(raw).hexdigest() == summary["runs_sha256"], "raw hash mismatch")
    rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
    schedule = manifest["schedule"]
    require(len(rows) == len(schedule) == summary["planned"] == summary["observed"] == 1998,
            "incomplete monthly campaign")
    require(summary["statuses"] == {"valid": len(rows)}, "invalid summary")
    data = defaultdict(dict)
    monthly = {}
    by_case = defaultdict(list)
    expected = {}
    warm_checks = 0
    io_by_block = Counter()
    faults_by_block = Counter()
    swap_pages = Counter()
    swap_workers = Counter()
    for plan, row in zip(schedule, rows, strict=True):
        require(all(row.get(k) == v for k,v in plan.items() if k != "execution_status") and row["execution_status"] == "completed", "schedule mismatch")
        ident = row["order"]
        w = row["worker"]
        require(row["status"] == "valid" and w["exit_status"] == 0 and not w["oom_killed"]
                and w["container_cleanup_verified"] and len(w["results"]) == 1,
                f"worker {ident} not valid")
        x = w["results"][0]
        require(x["status"] == "valid" and x["case_id"] == row["case_id"]
                and x["canonical_output_sha256"] == x["expected"]["sha256"]
                and x["output_rows"] == x["expected"]["rows"]
                and x["cache_state_before"]["verified"]
                and x["input_rows"] == 1_000_000, f"result {ident} not valid")
        affinity = w["affinity"]
        require(affinity["affinity"] == [0] and affinity["memory_max"] == 12*2**30
                and affinity["swap_max"] == 0 and affinity["pids_max"] == 256
                and affinity["cpu_max"] == "max 100000"
                and all(cpus == [0] for field in ("thread_affinity_before", "thread_affinity_after")
                        for cpus in x[field].values()), f"resource mismatch {ident}")
        p, c, v = row["package"], row["case_id"], row["version"]
        require(p in PROJECTS and c in CASES, f"unexpected project/case {ident}")
        image = manifest["images"]["images"][f"{p}-{v}"]
        require(row["image_id"] == image["image_id"], f"image mismatch {ident}")
        digests = x["input_dataset_sha256"], x["canonical_output_sha256"], x["output_rows"]
        require(expected.setdefault(c, digests) == digests, f"input/output mismatch {ident}")
        for file in x["cache_state_before"]["files"].values():
            require(min(file[point]["fraction"] for point in ("before","after")) >= .99,
                    f"file cache mismatch {ident}")
            warm_checks += 2
        label = "B" if row["is_duplicate_anchor"] else "A"
        key = p,c,v,label
        block = row["block"]
        require(block not in data[key], f"duplicate cell/block {ident}")
        m = x["metrics"]
        require(m["wall_ns"] > 0 and m["cpu_user_ns"] + m["cpu_system_ns"] > 0
                and not m["cgroup_throttled_usec"] and not m["cgroup_oom_events"],
                f"invalid metrics {ident}")
        data[key][block] = m
        by_case[p,c].append(m)
        io_by_block[block] += int(m["cgroup_io_read_bytes"] > 0)
        faults_by_block[block] += int(m["major_faults"] > 0)
        for name in ("pswpin", "pswpout"):
            delta = row["host_after"]["host_swap_pages"][name] - row["host_before"]["host_swap_pages"][name]
            require(delta >= 0, "host swap counters reset")
            swap_pages[name] += delta
            swap_workers[name] += int(delta > 0)
        if label == "A":
            for cutoff in row["cutoffs"]:
                month = cutoff[:7]
                require(monthly.setdefault((p,month),v) == v, "ambiguous monthly selection")
    require(all(set(group) == BLOCKS for group in data.values()), "missing block")
    months = sorted({month for _,month in monthly})
    require(months == [f"{2022+(10+i)//12:04}-{(10+i)%12+1:02}" for i in range(50)],
            "unexpected month panel")
    require(len(monthly) == 150 and len(data) == 333, "unexpected cell count")

    def value(m, metric):
        return (m["wall_ns"] if metric == "wall" else m["cpu_user_ns"]+m["cpu_system_ns"])/1e6

    def log_ratios(p,c,old,new,metric="wall",new_label="A"):
        a,b = data[p,c,old,"A"], data[p,c,new,new_label]
        return [math.log(value(a[k],metric)/value(b[k],metric)) for k in sorted(BLOCKS)]

    def stats(p,c,v,label="A"):
        ms = list(data[p,c,v,label].values())
        wall = [value(m,"wall") for m in ms]
        return {"median_wall_ms": st.median(wall),
                "median_cpu_ms": st.median(value(m,"cpu") for m in ms),
                "wall_cv": st.stdev(wall)/st.mean(wall),
                "median_cpu_equiv": st.median(m["cpu_core_equivalents"] for m in ms),
                "median_peak_lifetime_rss_mib": st.median(m["process_peak_rss_bytes_lifetime_through_phase"]/MIB for m in ms),
                "runs_with_cgroup_read": sum(m["cgroup_io_read_bytes"] > 0 for m in ms),
                "median_process_read_mib": st.median(m["process_io_delta"]["read_bytes"]/MIB for m in ms),
                "runs_with_major_fault": sum(m["major_faults"] > 0 for m in ms)}

    releases = [{"project":p,"case":c,"version":v,"label":a,**stats(p,c,v,a)}
                for p,c,v,a in sorted(data)]
    panel = []
    adjacent = []
    controls = []
    for p in PROJECTS:
        for c in CASES:
            baseline = monthly[p,months[0]]
            prev = None
            for month in months:
                v = monthly[p,month]
                panel.append({"month":month,"project":p,"case":c,"version":v,
                              "new_selected_version":v != prev,**stats(p,c,v),
                              **ratio(log_ratios(p,c,baseline,v)),
                              "cpu_speedup":ratio(log_ratios(p,c,baseline,v,"cpu"))["speedup"]})
                if prev is not None and v != prev:
                    adjacent.append({"month":month,"project":p,"case":c,"older":prev,"newer":v,
                                     **ratio(log_ratios(p,c,prev,v)),
                                     "cpu_speedup":ratio(log_ratios(p,c,prev,v,"cpu"))["speedup"]})
                prev = v
            controls.append({"project":p,"case":c,"version":prev,
                             **ratio(log_ratios(p,c,prev,prev,new_label="B"))})

    def aggregate(projects, a, b, metric="wall"):
        logs = [log_ratios(p,c,monthly[p,a],monthly[p,b],metric)
                for p in projects for c in CASES]
        return [st.mean(block) for block in zip(*logs)]

    scopes = [(p,(p,)) for p in PROJECTS]+[("all",PROJECTS)]
    index = [{"month":month,"scope":name,**ratio(aggregate(ps,months[0],month)),
              "cpu_speedup":ratio(aggregate(ps,months[0],month,"cpu"))["speedup"]}
             for month in months for name,ps in scopes]
    periods = []
    for name,ps in scopes:
        for a,b in [(months[0],"2024-12"),("2024-12","2025-12"),("2025-12",months[-1]),
                    ("2024-12",months[-1]),(months[0],months[-1])]:
            n = (int(b[:4])-int(a[:4]))*12+int(b[5:])-int(a[5:])
            logs = aggregate(ps,a,b)
            periods.append({"scope":name,"start":a,"end":b,"months":n,**ratio(logs),
                            "annualized_speedup":ratio([l*12/n for l in logs])["speedup"],
                            "cpu_speedup":ratio(aggregate(ps,a,b,"cpu"))["speedup"]})
    effects = []
    for p in PROJECTS:
        for c in CASES:
            for a,b in [(months[0],months[-1]),(months[0],"2024-12"),("2024-12","2025-12"),
                        ("2025-12",months[-1]),("2024-12",months[-1])]:
                old,new = monthly[p,a],monthly[p,b]
                effects.append({"project":p,"case":c,"start":a,"end":b,"older":old,"newer":new,
                                **ratio(log_ratios(p,c,old,new)),
                                "cpu_speedup":ratio(log_ratios(p,c,old,new,"cpu"))["speedup"]})
    # Difference in annualized log improvement: exponentiating gives the ratio
    # of later to earlier annualized speedup. Treat as exploratory, not causal.
    acceleration = []
    for name,ps in scopes:
        early = aggregate(ps,months[0],"2024-12")
        late = aggregate(ps,"2024-12",months[-1])
        acceleration.append({"scope":name,**ratio([b*12/24-a*12/25 for a,b in zip(early,late)])})
    sensitivity = []
    for name, pairs in [
        ("exclude_pandas_csv", [(p,c) for p in PROJECTS for c in CASES if (p,c) != ("pandas","csv-read-warm")]),
        ("exclude_pandas", [(p,c) for p in PROJECTS if p != "pandas" for c in CASES]),
        *((c, [(p,c) for p in PROJECTS]) for c in CASES),
    ]:
        for a,b in [(months[0],"2024-12"),("2024-12","2025-12"),("2025-12",months[-1]),
                    ("2024-12",months[-1])]:
            logs = [log_ratios(p,c,monthly[p,a],monthly[p,b]) for p,c in pairs]
            sensitivity.append({"scope":name,"start":a,"end":b,"workloads":len(pairs),
                                **ratio([st.mean(block) for block in zip(*logs)])})
    cvs = [r["wall_cv"] for r in releases if r["label"] == "A"]
    metrics = [m for group in data.values() for m in group.values()]
    meta = {
        "raw_runs_sha256": summary["runs_sha256"], "observations": len(rows),
        "unique_versions": {p:len({v for (project,_),v in monthly.items() if project==p}) for p in PROJECTS},
        "monthly_points_per_project":len(months),"blocks":len(BLOCKS),
        "elapsed_seconds":(datetime.fromisoformat(summary["completed_utc"])-datetime.fromisoformat(manifest["started_utc"])).total_seconds(),
        "total_phase_seconds":sum(m["wall_ns"] for m in metrics)/1e9,
        "verified_file_residency_checks":warm_checks,
        "cgroup_read_runs_by_block":dict(io_by_block),"major_fault_runs_by_block":dict(faults_by_block),
        "host_swap_pages_during_workers":dict(swap_pages),"host_swap_workers":dict(swap_workers),
        "median_wall_cv":st.median(cvs),"p90_wall_cv":st.quantiles(cvs,n=10,method="inclusive")[8],
        "cv_above_5pct":sum(x>.05 for x in cvs),"cv_above_10pct":sum(x>.10 for x in cvs),
        "cv_above_20pct":sum(x>.20 for x in cvs),
        "io_by_case":[{"project":p,"case":c,"n":len(ms),
                       "read_runs":sum(m["cgroup_io_read_bytes"]>0 for m in ms),
                       "major_fault_runs":sum(m["major_faults"]>0 for m in ms),
                       "median_process_read_mib":st.median(m["process_io_delta"]["read_bytes"]/MIB for m in ms),
                       "median_cpu_equiv":st.median(m["cpu_core_equivalents"] for m in ms)}
                      for (p,c),ms in sorted(by_case.items())],
        "interval_note":"Unadjusted 95% paired t intervals on six block log ratios. Same version reused across months; no independence assumption across months or tasks. Aggregate weights equal across tasks and projects.",
        "periods":periods,"acceleration":acceleration,"aa_controls":controls,"sensitivity":sensitivity
    }
    return meta, {"release_cells":releases,"monthly_panel":panel,"adjacent_effects":adjacent,
                  "project_index":index,"period_effects":effects,"period_index":periods,"sensitivity":sensitivity}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir",type=Path)
    args=parser.parse_args()
    meta,tables=analyze(args.run_dir)
    target=args.run_dir/"analysis"
    # Derived tables are deterministic and may be regenerated; never modify raw files.
    target.mkdir(exist_ok=True)
    for name,rows in tables.items():
        csv_write(target/f"{name}.csv",rows)
    (target/"analysis-summary.json").write_text(json.dumps(meta,indent=2,allow_nan=False)+"\n")
    print(f"Analyzed {meta['observations']} valid observations: {target}")


if __name__=="__main__":
    main()
