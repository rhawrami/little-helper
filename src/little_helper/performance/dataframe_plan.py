"""Static scheduling for the proposed dataframe pilot; never launches workers.

The old feasibility runner has different timing boundaries and must not accept
this design protocol. The proposed backend/adapters still need implementation
and correctness-only qualification before measurement is authorized.
"""
from __future__ import annotations

import json
import random
from collections import Counter
from pathlib import Path

from .. import paths
from .releases import file_sha

DEFAULT_PROTOCOL = paths.config_dir() / "benchmarks" / "dataframe-pilot-protocol.json"
STAGES = ("qualification", "pilot", "multicore", "monthly", "runtime-probe", "expanded-first-use", "expanded-hot-runtime", "expanded-5m-first-use", "expanded-5m-hot-runtime")
RUNTIME_CONDITIONS = ("first-use", "hot-runtime")


def runtime_conditions(stage):
    # Legacy designs have no new fields or changed schedule/order.
    values = stage.get("runtime_conditions")
    if values is None:
        return None
    if not isinstance(values, list) or not values or len(values) != len(set(values)) or any(v not in RUNTIME_CONDITIONS for v in values):
        raise ValueError("invalid runtime conditioning arms")
    return values



def load_protocol(path):
    path = Path(path)
    protocol = json.loads(path.read_text())
    if protocol.get("kind") != "dataframe_pilot_protocol" or protocol.get("schema_version") != 1:
        raise ValueError("expected dataframe pilot protocol schema 1")
    if protocol.get("status") != "design_only_execution_blocked":
        raise ValueError("this planner is restricted to a design-only protocol")
    grid_path=path.parent / protocol["release_grid"]
    if protocol.get("release_grid_sha256") and file_sha(grid_path)!=protocol["release_grid_sha256"]:
        raise ValueError("release grid digest differs from protocol")
    grid = json.loads(grid_path.read_text())
    if grid.get("kind") != "dataframe_release_grid" or grid.get("schema_version") != 1:
        raise ValueError("expected dataframe release grid schema 1")
    return protocol, grid


def plan(protocol, grid, stage_id):
    stages = {s["id"]: s for s in protocol["stages"]}
    stage = stages[stage_id]
    if any(type(stage[key]) is not int or stage[key] < 1 for key in ("rows", "threads", "blocks")):
        raise ValueError("stage rows, threads and blocks must be positive integers")
    conditions = runtime_conditions(stage)
    cases_by_id = {c["id"]: c for c in protocol["cases"]}
    if len(cases_by_id) != len(protocol["cases"]):
        raise ValueError("duplicate workload IDs")
    projects = protocol["projects"]
    if len(projects) != len(set(projects)):
        raise ValueError("duplicate project")
    releases = [r for r in grid["releases"] if r.get("pilot") and r["package"] in projects]
    cutoffs = sorted(grid["pilot_cutoffs"])
    if stage["release_selection"] == "pilot_endpoints":
        cutoffs = [cutoffs[0], cutoffs[-1]]
    elif stage["release_selection"] != "pilot":
        raise ValueError("unknown release selection")
    releases = [r for r in releases if r["cutoff_exclusive_utc"] in cutoffs]
    index = {(r["package"], r["cutoff_exclusive_utc"]): r for r in releases}
    if len(index) != len(releases) or set(index) != {(p, d) for p in projects for d in cutoffs}:
        raise ValueError("release panel is missing a cutoff/project or has duplicate cells")
    # A version repeated at another cutoff is measured once, not treated as a
    # distinct piece of software. Keep every linked cutoff in the task record.
    unique = {}
    for r in releases:
        if not r.get("version"):
            raise ValueError("expected a concrete version for proposed pilot; examine missing grid entry")
        key = (r["package"], r["version"])
        if key in unique:
            unique[key]["cutoffs"].append(r["cutoff_exclusive_utc"])
        else:
            unique[key] = {"package": r["package"], "version": r["version"], "metadata_status": r["status"],
                           "cutoffs": [r["cutoff_exclusive_utc"]]}
    selected_cases = stage["case_selection"]
    if selected_cases == "all":
        cases = list(cases_by_id.values())
    elif selected_cases == "qualification":
        cases = [c for c in cases_by_id.values() if c["qualification"]]
    elif isinstance(selected_cases, list) and len(selected_cases) == len(set(selected_cases)):
        cases = [cases_by_id[c] for c in selected_cases]
    else:
        raise ValueError("unknown case selection")
    if not cases:
        raise ValueError("empty workload selection")
    endpoints = {p: index[p, cutoffs[-1]]["version"] for p in projects}
    rng = random.Random(f"{protocol['seed']}:{stage_id}")
    for block in range(1, stage["blocks"] + 1):
        # Randomize workload/cache strata, then all project-version cells within
        # each stratum. Cache must be established anew before each observation.
        strata = cases.copy()
        rng.shuffle(strata)
        order = 0
        for case in strata:
            cells = []
            for key, r in unique.items():
                cells.append({**r, "environment_label": f"{key[0]}-{key[1]}-A",
                              "is_duplicate_anchor": False})
                if stage["duplicate_latest_anchor"] and case["anchor"] and key[1] == endpoints[key[0]]:
                    cells.append({**r, "environment_label": f"{key[0]}-{key[1]}-B",
                                  "is_duplicate_anchor": True})
            if conditions is not None:
                # A/B anchor labels remain distinct within each conditioning arm.
                cells = [{**cell, "runtime_condition": condition,
                          "environment_label":cell["environment_label"]+"-"+condition}
                         for cell in cells for condition in conditions]
            rng.shuffle(cells)
            for cell in cells:
                order += 1
                yield {"protocol_id": protocol["protocol_id"], "stage": stage_id, "block": block, "order": order, "case_id": case["id"],
                       "task": case["task"], "cache": case["cache"], "dataset_rows": stage["rows"],
                       "threads": stage["threads"], **cell, "eligibility_status": "adapter_unverified",
                       "execution_status": "not_executed_design_only"}


def add_dataframe_plan_parser(commands):
    p = commands.add_parser("dataframe-plan", help="static dataframe pilot schedule; no execution")
    p.add_argument("--protocol", default=str(DEFAULT_PROTOCOL))
    p.add_argument("--stage", choices=STAGES, default="pilot")
    p.add_argument("--output", help="optional new JSONL schedule file")
    def command(args):
        protocol, grid = load_protocol(args.protocol)
        rows = list(plan(protocol, grid, args.stage))
        print(json.dumps({"stage": args.stage, "planned_observations": len(rows),
                          "protocol_sha256": file_sha(Path(args.protocol)),
                          "release_grid_sha256": file_sha(Path(args.protocol).parent/protocol["release_grid"]),
                          "anchors": sum(r["is_duplicate_anchor"] for r in rows),
                          "by_project": Counter(r["package"] for r in rows),
                          "by_cache": Counter(r["cache"] for r in rows),
                          "status": "design_only_not_executed"}, indent=2))
        if args.output:
            with Path(args.output).open("x") as f:
                for row in rows:
                    f.write(json.dumps(row)+"\n")
    p.set_defaults(fn=command)
