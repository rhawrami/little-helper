#!/usr/bin/env python3
"""Build a deterministic, standalone offline dashboard from the monthly analysis."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import statistics

ROOT = Path(__file__).resolve().parents[1]
PROJECTS = ("pandas", "polars", "duckdb")
CASES = ("csv-read-warm", "group-high", "sales-report-warm")


def payload(run):
    analysis = run / "analysis"
    summary = json.loads((run / "summary.json").read_text())
    meta = json.loads((analysis / "analysis-summary.json").read_text())
    if hashlib.sha256((run / "runs.jsonl").read_bytes()).hexdigest() != summary["runs_sha256"] or meta["raw_runs_sha256"] != summary["runs_sha256"]:
        raise ValueError("monthly analysis/raw digest mismatch")
    def read(name):
        with (analysis / name).open(newline="") as f:
            return list(csv.DictReader(f))
    rows = read("monthly_panel.csv")
    months = sorted({r["month"] for r in rows})
    idx = {(r["month"],r["project"],r["case"]): r for r in rows}
    if len(months) != 50 or len(rows) != len(idx) or set(idx) != {(m,p,c) for m in months for p in PROJECTS for c in CASES}:
        raise ValueError("expected complete 50 x 3 x 3 panel")
    panel = []
    for m in months:
        cases = {}
        for c in CASES:
            records = {}
            for p in PROJECTS:
                r = idx[m,p,c]
                nums = {k: float(r[k]) for k in ("median_wall_ms","median_cpu_ms","median_peak_lifetime_rss_mib","speedup","ci95_low","ci95_high","wall_cv","cpu_speedup")}
                if not all(math.isfinite(n) and n >= 0 for n in nums.values()) or nums["median_wall_ms"] <= 0:
                    raise ValueError("nonfinite or invalid observation")
                records[p] = {"version":r["version"],"new":r["new_selected_version"]=="True",**nums}
            fastest = min(r["median_wall_ms"] for r in records.values())
            for r in records.values():
                r["gap"] = r["median_wall_ms"]/fastest
                r["rows_per_sec"] = 1e9/r["median_wall_ms"]
            cases[c] = {"projects":records,"spread":max(r["gap"] for r in records.values())}
        panel.append({"month":m,"cases":cases,"spread":statistics.geometric_mean(x["spread"] for x in cases.values())})
    index = {(r["month"],r["scope"]):r for r in read("project_index.csv")}
    if len(index) != 200:
        raise ValueError("expected 200 aggregate cells")
    for row in panel:
        row["index"] = {p:{k:float(index[row["month"],p][k]) for k in ("speedup","ci95_low","ci95_high","cpu_speedup")} for p in (*PROJECTS,"all")}
        row["gap_index"] = {p:statistics.geometric_mean(row["cases"][c]["projects"][p]["gap"] for c in CASES) for p in PROJECTS}
        row["pairwise"] = {f"{a}/{b}":statistics.geometric_mean(row["cases"][c]["projects"][a]["median_wall_ms"]/row["cases"][c]["projects"][b]["median_wall_ms"] for c in CASES) for a,b in (("pandas","polars"),("pandas","duckdb"),("polars","duckdb"))}
    return {"panel":panel,"n":summary["observed"],"hash":summary["runs_sha256"],"elapsed":meta["elapsed_seconds"],"versions":meta["unique_versions"]}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run",type=Path)
    parser.add_argument("--output",type=Path,default=ROOT/"analysis/dataframe/performance.html")
    args=parser.parse_args()
    data=payload(args.run)
    template=(ROOT/"analysis/dataframe/template.html").read_text()
    css=(ROOT/"analysis/census/report.css").read_text()
    result=template.replace("/* SHARED_REPORT_CSS */",css).replace("/* EMBEDDED_DATA */",json.dumps(data,separators=(",",":"),allow_nan=False).replace("</","<\\/"))
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(result)
    print(f"Wrote {args.output} ({len(result):,} characters)")

if __name__=="__main__":
    main()
