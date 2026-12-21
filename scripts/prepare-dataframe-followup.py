#!/usr/bin/env python3
"""Freeze a four-cutoff follow-up protocol and stage already acquired wheels offline.

Never builds or launches any containers, performs timings, or downloads.
"""
from pathlib import Path
import json
import os
import shutil

from little_helper.performance.df_artifacts import artifact_index, sha256, verify_wheel, verify_requirements
from little_helper.performance.df_backend import stage_context, verify_context, DEFAULT_BASE, verify_fixture
from little_helper.performance.dataframe_plan import load_protocol,plan

ROOT=Path(__file__).resolve().parents[1]
CONF=ROOT/"config/benchmarks"
LOCAL=ROOT/"data/benchmark-local/dataframe-v1"
MONTHLY=CONF/"dataframe-monthly"
TARGET=CONF/"dataframe-followup"
SOURCE_WHEELS=LOCAL/"monthly-artifacts"
WHEELS=LOCAL/"followup-artifacts"
CONTEXT=LOCAL/"image-context-followup"
MONTHS=("2022-11","2024-12","2025-12","2026-12")


def read(p):return json.loads(p.read_text())
def write_once(path,obj):
    raw=json.dumps(obj,indent=2,allow_nan=False)+"\n"
    if path.exists():
        if path.read_text()!=raw:raise ValueError(f"refusing to replace changed frozen record: {path}")
    else:path.write_text(raw)


def freeze():
    source_grid=MONTHLY/"release_grid.json";source_lock=MONTHLY/"wheel-lock-candidates.json"
    grid=read(source_grid);lock=read(source_lock);protocol=read(MONTHLY/"protocol.json")
    if protocol["release_grid_sha256"]!=sha256(source_grid) or protocol["wheel_lock_sha256"]!=sha256(source_lock):
        raise ValueError("monthly sources no longer match frozen protocol")
    cuts=[c for c in grid["pilot_cutoffs"] if c[:7] in MONTHS]
    if len(cuts)!=4:raise ValueError("unexpected midpoint selection")
    releases=[r for r in grid["releases"] if r["cutoff_exclusive_utc"] in cuts]
    ids={f"{r['package']}-{r['version']}" for r in releases}
    if len(releases)!=12 or len(ids)!=12:raise ValueError("expected four distinct dates per project")
    envs=[{**e,"cutoffs":[c for c in e["cutoffs"] if c in cuts]} for e in lock["environments"] if e["id"] in ids]
    if {e["id"] for e in envs}!=ids:raise ValueError("missing lock environment")
    TARGET.mkdir(exist_ok=True)
    write_once(TARGET/"release_grid.json",{**grid,"cutoffs":cuts,"pilot_cutoffs":cuts,"releases":releases,"parent_grid_sha256":sha256(source_grid)})
    write_once(TARGET/"wheel-lock-candidates.json",{**lock,"environments":envs,"release_grid_sha256":sha256(TARGET/"release_grid.json"),
                      "parent_lock_sha256":sha256(source_lock),"note":"Exact subset of previously acquired monthly environment pins; no dependency reselection."})
    stages=[{"id":"runtime-probe","purpose":"Paired first-use versus one same-operation warmup on the three monthly sentinels.",
             "release_selection":"pilot","case_selection":"qualification","rows":1_000_000,"threads":1,"blocks":6,
             "duplicate_latest_anchor":False,"runtime_conditions":["first-use","hot-runtime"],"runtime_mapping_diagnostics":True,"phase_hwm":True}]
    for rows,prefix in [(1_000_000,"expanded"),(5_000_000,"expanded-5m")]:
        for arm in ("first-use","hot-runtime"):
            stages.append({"id":prefix+"-"+arm,"purpose":"All 12 registered workloads; choose runtime arm after probe, keep scales and arms distinct.",
                           "release_selection":"pilot","case_selection":"all","rows":rows,"threads":1,"blocks":6,
                           "duplicate_latest_anchor":True,"runtime_conditions":[arm],"runtime_mapping_diagnostics":False,"phase_hwm":True})
    protocol={**protocol,"protocol_id":"dataframe-followup-v2","parent_protocol_sha256":sha256(MONTHLY/"protocol.json"),
              "release_grid_sha256":sha256(TARGET/"release_grid.json"),"wheel_lock_sha256":sha256(TARGET/"wheel-lock-candidates.json"),
              "stages":stages}
    protocol["common_result"]["warmup"]="Separate randomized first-use and hot-runtime arms. First-use has fresh process/connection and no task warmup; file data cache independently conditioned. Hot-runtime repeats the same operation once untimed with warm file cache if applicable, releases output, retains immutable prepared inputs/connection, then conditions and verifies scheduled cache. Full warmup digest checked in untimed validation; timed run checks warmup row count and verifies measured output digest outside time."
    protocol["execution"]["preconditioning"]="Fresh tiny and full validation of exact protocol, fixture, images, runtime arm, and case cache condition. No global cache drop or system service changes."
    protocol["metrics"]["rss_phase_extension"]="Optional kernel per-process VmHWM reset just before timing; report null on unavailable, preserve reconstructed lifetime peak separately. Diagnostic probe captures smaps outside timer, not exact fault attribution."
    write_once(TARGET/"protocol.json",protocol)
    return envs


def stage(envs):
    parent_report=read(SOURCE_WHEELS/"verified-wheels.json")
    if parent_report["lock_sha256"]!=sha256(MONTHLY/"wheel-lock-candidates.json"):
        raise ValueError("source verification does not bind monthly lock")
    WHEELS.mkdir(exist_ok=True);(WHEELS/"wheels").mkdir(exist_ok=True)
    reports={}
    for filename,artifact in artifact_index(envs).items():
        source=SOURCE_WHEELS/"wheels"/filename;dest=WHEELS/"wheels"/filename
        if not source.is_file() or parent_report["wheels"][filename]["sha256"]!=artifact["sha256"]:
            raise ValueError("missing or unverified source wheel "+filename)
        if not dest.exists():
            try:os.link(source,dest)
            except OSError:shutil.copy2(source,dest)
        reports[filename]=verify_wheel(dest,artifact)
    for e in envs:verify_requirements(e,reports,"3.11.16")
    write_once(WHEELS/"verified-wheels.json",{"schema_version":1,"lock_sha256":sha256(TARGET/"wheel-lock-candidates.json"),
               "python":"3.11.16","status":"verified_archives_and_metadata_not_installed",
               "wheels":reports,"environment_ids":[e["id"] for e in envs],
               "parent_verification_sha256":sha256(SOURCE_WHEELS/"verified-wheels.json")})
    if not CONTEXT.exists():stage_context(TARGET/"wheel-lock-candidates.json",DEFAULT_BASE,WHEELS,CONTEXT)
    context=verify_context(CONTEXT)
    if context["lock_sha256"]!=sha256(TARGET/"wheel-lock-candidates.json") or any(sha256(ROOT/"src/little_helper/performance"/p.split("/")[-1])!=h for p,h in context["files"].items() if p.startswith("app/")):
        raise ValueError("staged follow-up context differs from current code or lock; preserve and stage a new context")
    for fixture in ("fixture-tiny","fixture-1m","fixture-5m"):verify_fixture(LOCAL/fixture)
    print("Offline follow-up context verified:",CONTEXT)
    protocol,grid=load_protocol(TARGET/"protocol.json")
    for s in protocol["stages"]:
        jobs=list(plan(protocol,grid,s["id"]))
        print(s["id"],len(jobs),"observations",sum(j["is_duplicate_anchor"] for j in jobs),"A/A controls")
    print("Protocol SHA-256:",sha256(TARGET/"protocol.json"))


if __name__=="__main__":
    stage(freeze())
