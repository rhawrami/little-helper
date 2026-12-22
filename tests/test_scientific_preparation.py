"""Tiny standard-library checks; no target-package imports or timing."""
from datetime import datetime,timezone
import json
from pathlib import Path
from little_helper.performance.scientific_cases import fixture_arrays,write_fixture
from little_helper.performance.scientific_plan import select_version,wheel_candidates,build

def file(v,when,py="cp311",rp=">=3.11",yanked=False):
    return {"filename":f"demo-{v}-{py}-{py}-manylinux_2_17_x86_64.whl","upload_time_iso_8601":when,
            "requires_python":rp,"yanked":yanked,"url":"https://example.invalid/wheel","digests":{"sha256":"0"*64},"size":1}

def test_selection_not_fallback_when_latest_wheel_missing():
    cutoff=datetime(2024,12,16,tzinfo=timezone.utc)
    releases={"1.0":[file("1.0","2024-11-01T00:00:00Z")],
              "1.1":[file("1.1","2024-12-01T00:00:00Z","cp313",">=3.13")],
              "1.2rc1":[file("1.2rc1","2024-12-02T00:00:00Z")],
              "1.3":[file("1.3","2024-12-16T00:00:00Z")],
              "1.4":[file("1.4","2024-12-03T00:00:00Z",yanked=True)]}
    assert select_version(releases,cutoff)=="1.1"
    assert not wheel_candidates(releases["1.1"],cutoff,"3.11.16")
    assert wheel_candidates(releases["1.1"],cutoff,"3.13.0")

def test_full_calendar_and_unavailable():
    data={p:{"1.0":[file("1.0","2022-11-01T00:00:00Z")]} for p in ("numpy","scipy","scikit-learn")}
    rows=build(data,["3.11.16"])
    assert len(rows)==150
    assert rows[0]["cutoff_exclusive_utc"]=="2022-11-16T00:00:00+00:00"
    assert rows[-1]["cutoff_exclusive_utc"]=="2026-12-16T12:00:00+00:00"
    assert all(r["status"]=="wheel_candidate" for r in rows)

def test_fixture_deterministic(tmp_path):
    scale={"train":32,"test":8,"features":4,"matrix":8}
    a=write_fixture(tmp_path/"a",scale,45)
    b=write_fixture(tmp_path/"b",scale,45)
    assert a==b
    assert a["arrays"]["x_train"]["bytes"]==32*4*8
    assert a["arrays"]["x_test"]["sha256"]!=a["arrays"]["x_train"]["sha256"]
    v=fixture_arrays(scale,45)
    assert set(v["yc_train"][1])=={0.,1.}
