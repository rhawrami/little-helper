"""Construct immutable monthly sentinel campaign specifications; no execution."""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

from .dataframe_plan import DEFAULT_PROTOCOL
from .df_artifacts import sha256
from .releases import json_write


def create_monthly_config(panel_path, pilot_protocol, pilot_lock, output):
    panel_path,output=Path(panel_path),Path(output)
    panel=json.loads(panel_path.read_text())
    prior=json.loads(Path(pilot_protocol).read_text())
    old_lock=json.loads(Path(pilot_lock).read_text())
    rows=[r for r in panel["rows"] if r["cutoff_exclusive_utc"][:7]>="2022-11"]
    if len(rows)!=150 or any(r["status"]!="wheel_candidate" for r in rows):
        raise ValueError("balanced monthly panel has missing calendar cells")
    dates=sorted({r["cutoff_exclusive_utc"] for r in rows})
    entries={}; grid=[]
    for row in rows:
        r={**row,"pilot":True,"status":"wheel_candidate_pending_metadata_and_runtime"}
        grid.append(r)
        key=(r["package"],r["version"])
        if key in entries:
            if entries[key]["wheel_candidates"]!=r["wheel_candidates"]:
                raise ValueError("version has different artifact identities")
            entries[key]["cutoffs"].append(r["cutoff_exclusive_utc"])
        else:entries[key]={**r,"cutoffs":[r["cutoff_exclusive_utc"]]}
    if len(entries)!=108:raise ValueError("unexpected unique count")
    shared={}
    for e in old_lock["environments"]:
        for a in e["artifacts"]:
            shared[a["package"],a["version"]]=a
    envs=[]
    for (p,v),r in entries.items():
        pins={p:v,"numpy":"2.2.6" if p=="pandas" and int(v.split(".")[0])>=3 else "1.26.4","pyarrow":"18.1.0"}
        if p=="pandas":pins.update({"python-dateutil":"2.9.0.post0","six":"1.17.0","pytz":"2025.2","tzdata":"2025.2"})
        targets={a["package"]:a for a in r["wheel_candidates"]}
        if "polars-runtime-32" in targets:pins["polars-runtime-32"]=v
        artifacts=[targets[k] if k in targets else shared[k,version] for k,version in pins.items()]
        envs.append({"id":f"{p}-{v}","package":p,"version":v,"pilot":True,"bridge":False,
                     "cutoff_exclusive_utc":r["cutoff_exclusive_utc"],"cutoffs":r["cutoffs"],
                     "pins":pins,"artifacts":artifacts,"status":"candidate_actual_wheel_metadata_verification_required"})
    output.mkdir(parents=True,exist_ok=False)
    json_write(output/"release_grid.json",{"schema_version":1,"kind":"dataframe_release_grid",
        "status":"metadata_only","source_panel_sha256":sha256(panel_path),"cutoffs":dates,"pilot_cutoffs":dates,"releases":grid})
    json_write(output/"wheel-lock-candidates.json",{"schema_version":1,"kind":"dataframe_wheel_lock_candidates",
        "status":"candidate_actual_wheel_metadata_verification_required","python":old_lock["python"],"platform":old_lock["platform"],
        "source_panel_sha256":sha256(panel_path),"release_grid_sha256":sha256(output/"release_grid.json"),
        "dependency_artifact_source_sha256":sha256(pilot_lock),
        "note":"Fixed observed pilot dependency cohorts. All requirements verified against actual wheel METADATA before image staging.",
        "environments":envs})
    protocol=copy.deepcopy(prior)
    protocol.update(protocol_id="dataframe-monthly-sentinel-v1",release_grid="release_grid.json",
        source_monthly_panel_sha256=sha256(panel_path),stages=[{
            "id":"monthly","purpose":"Balanced monthly sentinel panel; not causal attribution or the full 12-case basket.",
            "release_selection":"pilot","case_selection":"qualification","rows":1000000,
            "threads":1,"blocks":6,"duplicate_latest_anchor":True}])
    protocol["release_grid_sha256"]=sha256(output/"release_grid.json")
    protocol["wheel_lock_sha256"]=sha256(output/"wheel-lock-candidates.json")
    protocol["execution"]["preconditioning"]="Untimed tiny and full correctness checks on every selected release before timing; warm input verification per file observation."
    json_write(output/"protocol.json",protocol)
    return len(envs)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--panel",required=True);p.add_argument("--pilot-protocol",default=str(DEFAULT_PROTOCOL))
    p.add_argument("--pilot-lock",required=True);p.add_argument("--output",required=True)
    a=p.parse_args()
    print(create_monthly_config(a.panel,a.pilot_protocol,a.pilot_lock,a.output))


if __name__=="__main__":
    main()
