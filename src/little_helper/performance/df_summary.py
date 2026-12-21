"""Pure derived summaries of an already-completed/partial dataframe campaign."""
from __future__ import annotations

import json
import math
import statistics
from collections import Counter,defaultdict
from pathlib import Path

from .releases import version_key
# Two-sided .975 Student t quantile for degrees of freedom 1..30.
T975=(None,12.706,4.303,3.182,2.776,2.571,2.447,2.365,2.306,2.262,2.228,2.201,2.179,2.160,
      2.145,2.131,2.120,2.110,2.101,2.093,2.086,2.080,2.074,2.069,2.064,2.060,2.056,2.052,2.048,2.045,2.042)


def observation(row):
    if row.get("status")!="valid":return None
    result=(row["worker"].get("results") or [None])[0]
    if not result or result.get("status")!="valid":return None
    ns=result.get("metrics",{}).get("wall_ns")
    if not isinstance(ns,(float,int)) or ns<=0:return None
    return (ns/1e9,result["input_dataset_sha256"],result["canonical_output_sha256"])


def paired(old,new):
    logs=[]
    for block in sorted(old.keys()&new.keys()):
        a,b=old[block],new[block]
        if a[1:]!=b[1:]:continue # no silent mismatched input/output pairing
        logs.append(math.log(a[0])-math.log(b[0]))
    if not logs:return {"paired_blocks":0,"geometric_speedup":None,"ci95":None}
    mean=statistics.mean(logs);n=len(logs);ci=None
    if n>1:
        critical=T975[n-1] if n-1<=30 else 2.042 # conservative approximation for >30 df
        half=critical*statistics.stdev(logs)/math.sqrt(n)
        ci=[math.exp(mean-half),math.exp(mean+half)]
    return {"paired_blocks":n,"geometric_speedup":math.exp(mean),"ci95":ci,
            "paired_log_sd":statistics.stdev(logs) if n>1 else None}


def summarize(rows,schedule):
    cells=defaultdict(list);valid=defaultdict(dict);seen=set()
    planned=Counter((r["package"],r["case_id"],r["environment_label"]) for r in schedule)
    for r in rows:
        key=(r["package"],r["case_id"],r["environment_label"])
        unique=(key,r["block"])
        if unique in seen:raise ValueError("duplicate block/observation")
        seen.add(unique)
        cells[key].append(r)
        o=observation(r)
        if o:valid[key][r["block"]]=o
    report=[]
    for key in sorted(set(planned)|set(cells)):
        values=[x[0] for x in valid[key].values()]
        mean=statistics.mean(values) if values else None
        report.append({"project":key[0],"case_id":key[1],"environment_label":key[2],"planned":planned[key],
                       "observed":len(cells[key]),"valid":len(values),"statuses":dict(Counter(r["status"] for r in cells[key])),
                       "median_seconds":statistics.median(values) if values else None,"mean_seconds":mean,
                       "cv":statistics.stdev(values)/mean if len(values)>1 and mean else None})
    groups=defaultdict(list)
    for key in planned:
        if key[2].endswith("-A"):groups[key[:2]].append(key)
    comparisons=[];anchors=[]
    for (project,case),keys in groups.items():
        keys.sort(key=lambda key:version_key(key[2][len(project)+1:-2]))
        for old,new in zip(keys,keys[1:]):
            comparisons.append({"project":project,"case_id":case,"older":old[2],"newer":new[2],
                                **paired(valid[old],valid[new])})
        for key in keys:
            alt=(*key[:2],key[2][:-1]+"B")
            if alt in planned:
                anchors.append({"project":project,"case_id":case,"A":key[2],"B":alt[2],**paired(valid[key],valid[alt])})
    return {"planned_observations":len(schedule),"observed":len(rows),"cells":report,
            "adjacent_release_effects":comparisons,"aa_controls":anchors,
            "note":"Paired t intervals on log runtimes, conditional on matched valid blocks; pilot estimates exploratory."}


def conditioned_summary(rows,schedule):
    """Keep conditioning arms separate; compare A trials within matching blocks."""
    arms=sorted({r["runtime_condition"] for r in schedule})
    if any(r.get("runtime_condition") not in arms for r in rows):
        raise ValueError("observed unknown runtime conditioning arm")
    def canonical(row):
        arm=row["runtime_condition"]
        label=row["environment_label"]
        suffix="-"+arm
        if not label.endswith(suffix):raise ValueError("runtime arm/label mismatch")
        return {**row,"environment_label":label[:-len(suffix)]}
    per_arm={arm:summarize([canonical(r) for r in rows if r["runtime_condition"]==arm],
                           [canonical(r) for r in schedule if r["runtime_condition"]==arm])
             for arm in arms}
    cells=defaultdict(dict);cpu_cells=defaultdict(dict);diagnostics=defaultdict(list);mapping_deltas=defaultdict(list)
    for r in rows:
        if r["status"]!="valid":continue
        x=observation(r)
        if not x:continue
        key=(r["package"],r["version"],r["case_id"],r["runtime_condition"],r["is_duplicate_anchor"])
        if r["block"] in cells[key]:raise ValueError("duplicate conditioned observation")
        cells[key][r["block"]]=x
        result=r["worker"]["results"][0];m=result["metrics"]
        diagnostics[key].append(m)
        cpu=(m.get("cpu_user_ns",0)+m.get("cpu_system_ns",0))/1e9
        if cpu>0:cpu_cells[key][r["block"]]=(cpu,*x[1:])
        md=(result.get("runtime_mapping_diagnostics") or {}).get("delta") or {}
        if md.get("available"):mapping_deltas[key].append(md)
    effects=[]
    for p,v,c,arm,dup in sorted(cells):
        if arm!="first-use" or dup:continue
        k=(p,v,c,"hot-runtime",False)
        if k in cells:
            effects.append({"project":p,"version":v,"case_id":c,**paired(cells[p,v,c,arm,dup],cells[k]),
                            "cpu_time_comparison":paired(cpu_cells[p,v,c,arm,dup],cpu_cells[k])})
    def median_metric(ms,fn):
        xs=[x for m in ms if (x:=fn(m)) is not None]
        return statistics.median(xs) if xs else None
    diagnostic_rows=[]
    for (p,v,c,arm,dup),ms in sorted(diagnostics.items()):
        key=(p,v,c,arm,dup)
        maps=mapping_deltas[key]
        classes=sorted({k for m in maps for k in m["classes"]})
        # Missing category in a successful snapshot delta means zero change.
        map_median={k:statistics.median(m["classes"].get(k,{}).get("rss_bytes",0) for m in maps)
                    for k in classes}
        paths=sorted({k for m in maps for k in m["paths"] if k.startswith(("/opt/bench-env/","/usr/","/lib/","/lib64/","/fixture/"))})
        path_medians={k:statistics.median(m["paths"].get(k,{}).get("rss_bytes",0) for m in maps) for k in paths}
        top_paths=[{"path":path,"median_rss_delta_bytes":delta} for path,delta in
                   sorted(path_medians.items(),key=lambda item:(-abs(item[1]),item[0]))[:10] if delta!=0]
        diagnostic_rows.append({"project":p,"version":v,"case_id":c,"runtime_condition":arm,"is_duplicate_anchor":dup,
            "valid":len(ms),
            "median_wall_ms":median_metric(ms,lambda m:m["wall_ns"]/1e6),
            "median_cpu_ms":median_metric(ms,lambda m:(m["cpu_user_ns"]+m["cpu_system_ns"])/1e6),
            "major_fault_runs":sum(m["major_faults"]>0 for m in ms),
            "median_major_faults":median_metric(ms,lambda m:m["major_faults"]),
            "positive_cgroup_read_runs":sum((m.get("cgroup_io_read_bytes") or 0)>0 for m in ms),
            "median_process_read_bytes":median_metric(ms,lambda m:(m.get("process_io_delta") or {}).get("read_bytes")),
            "median_phase_peak_rss_bytes":median_metric(ms,lambda m:m.get("phase_rss_peak_kernel_hwm_bytes")),
            "available_mapping_deltas":len(maps),"median_mapped_rss_delta_bytes_by_class":map_median,
            "top_mapped_file_rss_deltas":top_paths})
    return {"by_runtime_condition":per_arm,"first_use_vs_hot_runtime":effects,"diagnostics":diagnostic_rows,
            "note":"No pooling of first-use and warmed runtime. Paired ratios compare matching A trials only; ratios above 1 mean the numerator (first-use) takes longer."}


def summary_from_path(path):
    p=Path(path);m=json.loads((p/"manifest.json").read_text())
    with (p/"runs.jsonl").open() as f:rows=[json.loads(line) for line in f if line.strip()]
    if any("runtime_condition" in j for j in m["schedule"]):return conditioned_summary(rows,m["schedule"])
    return summarize(rows,m["schedule"])


def add_summary_parser(commands):
    p=commands.add_parser("dataframe-summary",help="summarize an existing timed campaign, never execute jobs")
    p.add_argument("run_dir")
    p.set_defaults(fn=lambda a:print(json.dumps(summary_from_path(a.run_dir),indent=2,allow_nan=False)))
