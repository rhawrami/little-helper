"""Metadata/planner tests only: never create workers or time a benchmark."""
import csv
import json
from collections import Counter
from pathlib import Path

import pytest

from little_helper.performance.dataframe_plan import DEFAULT_PROTOCOL, load_protocol, plan
from little_helper.performance.releases import (
    latest_at, tag_map, version_key, wheel_rank,
)
from little_helper.performance.runner import validate_suite


def test_final_version_order_and_cutoff():
    assert version_key("0.10.0") > version_key("0.9.99")
    assert version_key("1.0") == version_key("1.0.0")
    assert version_key("1.0.post1") > version_key("1.0")
    assert version_key("2.0rc1") is None
    assert version_key("2.0.dev1") is None
    def file(date, yanked=False):
        return {"upload_time_iso_8601": date, "yanked": yanked}
    releases = {
        "1.0.0": [file("2022-12-01T12:00:00Z")],
        "1.1.0": [file("2022-12-30T12:00:00Z", True)],
        "1.1.1": [],
        "1.2.0": [file("2023-01-01T00:00:00Z")],
        "2.0rc1": [file("2022-12-10T12:00:00Z")],
    }
    assert latest_at("pandas", releases, "2023-01-01") == "1.0.0"
    assert latest_at("pandas", releases, "2023-01-02") == "1.2.0"


def test_abi_candidates():
    assert wheel_rank("pandas-1.5.2-cp311-cp311-manylinux_2_17_x86_64.whl") == 0
    assert wheel_rank("polars-0.15.9-cp37-abi3-manylinux_2_17_x86_64.whl") == 1
    assert wheel_rank("polars-2.2.0-py3-none-any.whl") == 3
    assert wheel_rank("duckdb-2.0.1-cp312-abi3-manylinux_2_28_x86_64.whl") is None
    assert wheel_rank("a-1.0-cp310-cp310-manylinux_2_17_x86_64.whl") is None
    assert wheel_rank("a-1.0-cp311-cp311-musllinux_1_2_x86_64.whl") is None
    assert wheel_rank("a-1.0-cp311-cp311-manylinux_2_17_aarch64.whl") is None


def test_annotated_tag_peeling(tmp_path):
    f = tmp_path / "repo.tags"
    f.write_text(f"{'a'*40}\trefs/tags/v1.0\n{'b'*40}\trefs/tags/v1.0^{{}}\n")
    assert tag_map(f)["v1.0"] == {
        "tag": "v1.0", "tag_object": "a"*40, "commit_candidate": "b"*40, "peeled": True,
    }


def test_catalog_and_lock_manifest():
    protocol, grid = load_protocol(DEFAULT_PROTOCOL)
    directory = Path(DEFAULT_PROTOCOL).parent / "dataframe-releases"
    with (directory / "release_catalog.csv").open() as f:
        data = list(csv.DictReader(f))
    assert Counter(r["package"] for r in data) == {"pandas": 122, "polars": 435, "duckdb": 173}
    assert len(grid["releases"]) == 15
    assert len([r for r in grid["releases"] if r["pilot"]]) == 9
    assert all(r["status"] == "metadata_candidate" and r["wheel_candidates"] and r["source_tags"]
               for r in grid["releases"])
    newest = {(r["package"], r["version"]) for r in grid["releases"]
              if r["cutoff_exclusive_utc"] == "2026-12-01"}
    assert newest == {("pandas", "3.1.2"), ("polars", "2.2.0"), ("duckdb", "2.0.1")}
    locks = json.loads((directory / "wheel-lock-candidates.json").read_text())
    assert len(locks["environments"]) == 16
    bridge = next(x for x in locks["environments"] if x["bridge"])
    assert bridge["package"] == "pandas" and bridge["version"] == "2.2.3"
    assert bridge["pins"]["numpy"] == "2.2.6"
    assert all(set(x["pins"]) == {a["package"] for a in x["artifacts"]} for x in locks["environments"])
    with pytest.raises(ValueError):
        validate_suite(protocol)  # Intentional separation from legacy executable schema.


@pytest.mark.parametrize("stage,total,anchors,blocks", [
    ("qualification", 162, 54, 6), ("pilot", 1170, 90, 10), ("multicore", 270, 0, 10),
])
def test_plan_is_balanced_and_reproducible(stage, total, anchors, blocks):
    protocol, grid = load_protocol(DEFAULT_PROTOCOL)
    jobs = list(plan(protocol, grid, stage))
    assert jobs == list(plan(protocol, grid, stage))
    assert len(jobs) == total
    assert sum(j["is_duplicate_anchor"] for j in jobs) == anchors
    assert Counter(j["block"] for j in jobs) == {b: total//blocks for b in range(1, blocks + 1)}
    keys = lambda row: (row["block"], row["case_id"], row["environment_label"])
    assert len(set(map(keys, jobs))) == len(jobs)
    assert all(j["execution_status"] == "not_executed_design_only" for j in jobs)
    assert set(j["package"] for j in jobs) == {"pandas", "polars", "duckdb"}
    if stage == "pilot":
        assert sum(j["cache"] == "cold-file" for j in jobs) == 270
    # Duplicate anchors have their exact A counterpart in same stratum/block.
    by_key = {keys(j): j for j in jobs}
    for j in jobs:
        if j["is_duplicate_anchor"]:
            assert j["environment_label"].endswith("-B")
            a = by_key[j["block"], j["case_id"], j["environment_label"][:-1]+"A"]
            assert a["package"] == j["package"] and a["version"] == j["version"]


def test_exact_monthly_midpoints_and_inventory():
    from datetime import datetime
    from little_helper.performance.monthly_panel import midpoint_cutoffs
    from little_helper.performance.releases import time_value
    assert len(midpoint_cutoffs())==60
    assert midpoint_cutoffs()[0]=="2022-01-16T12:00:00+00:00"
    assert midpoint_cutoffs(2024,2024)[1]=="2024-02-15T12:00:00+00:00"
    root=Path(DEFAULT_PROTOCOL).parent/"dataframe-releases"/"monthly-panel"
    panel=json.loads((root/"monthly_release_panel.json").read_text())
    assert panel["status"]=="metadata_only_not_authorized"
    assert panel["cutoffs"]==midpoint_cutoffs()
    rows=panel["rows"]
    assert len(rows)==180
    assert len({(r["package"],r["version"]) for r in rows})==131
    assert len({(r["package"],r["version"]) for r in rows if r["status"]=="wheel_candidate"})==119
    assert sum(r["status"]=="wheel_candidate" for r in rows)==161
    assert all(r["status"]=="wheel_candidate" for r in rows if r["cutoff_exclusive_utc"][:7]>="2022-11")
    for r in rows:
        assert version_key(r["version"]) is not None
        assert r["source_tags"]
        for a in r["wheel_candidates"]:
            assert time_value(a["upload_utc"])<datetime.fromisoformat(r["cutoff_exclusive_utc"])
    assert all(r["artifact_signatures"]<=1 for r in panel["unique_releases"])
    assert len({(r["package"],r["version"]) for r in rows if r["cutoff_exclusive_utc"][:4]>="2025"})==55


def test_monthly_campaign_schedule_and_exact_profiles():
    from little_helper.performance.df_adapter_profiles import PROFILES,SOURCE_WHEEL_SHA256
    from little_helper.performance.df_artifacts import artifact_index,selected_environments,sha256
    conf=Path(DEFAULT_PROTOCOL).parent/"dataframe-monthly"
    protocol,grid=load_protocol(conf/"protocol.json")
    schedule=list(plan(protocol,grid,"monthly"))
    assert len(schedule)==1998 and sum(r["is_duplicate_anchor"] for r in schedule)==54
    assert len({(r["package"],r["version"]) for r in schedule})==108
    assert len({(r["package"],r["cutoffs"][i]) for r in schedule for i in range(len(r["cutoffs"]))})==150
    assert Counter(r["block"] for r in schedule)=={i:333 for i in range(1,7)}
    assert set(r["case_id"] for r in schedule)=={"csv-read-warm","group-high","sales-report-warm"}
    lock=json.loads((conf/"wheel-lock-candidates.json").read_text())
    assert protocol["wheel_lock_sha256"]==sha256(conf/"wheel-lock-candidates.json")
    assert len(artifact_index(selected_environments(lock)))==130
    for e in lock["environments"]:
        a=next(a for a in e["artifacts"] if a["package"]==e["package"])
        assert SOURCE_WHEEL_SHA256[e["package"]][e["version"]]==a["sha256"]
        assert e["version"] in PROFILES[e["package"]]
